"""
Robo do Procon: notificacao do Procon que chega por e-mail vira caso no FaceJud
(Ouvidoria, bloco Procon). Roda dentro da varredura de hora em hora (MODO=prazos).

O corpo do e-mail e generico; os dados estao so no PDF anexo. Este robo NAO le o
PDF: ele acha a mensagem no Gmail, baixa os anexos e manda tudo ao FaceJud, que le
com a IA, casa o cliente, evita caso duplicado e responde o que fez.

Repo PUBLICO: nada de nome de cliente, e-mail de terceiro ou endereco privado aqui.
Tudo vem de Secrets (ou do config_local.json no PC):
  PROCON_BUSCA          busca do Gmail (ex.: to:... from:... has:attachment newer_than:10d)
  FACEJUD_PROCON_URL    endereco completo da porta do FaceJud
  FACEJUD_PROCON_TOKEN  chave da porta (Bearer)
Faltando algum, a etapa e pulada (uma linha de log). Em DRY_RUN basta a busca:
so mostra o que faria, sem chamar o FaceJud, sem etiquetar e sem Telegram.

O log do GitHub Actions de repo publico e publico: aqui so se imprime contagem,
nunca nome de consumidor, assunto ou remetente (salvo em DRY_RUN, que roda no PC).
"""

import os
import re
import base64
import html
import requests

L_PROCON = "🏛️ Procon no FaceJud"
MAX_TOTAL = 20 * 1024 * 1024        # soma dos anexos por e-mail (a IA aceita 32 MB por pedido, em base64)
MAX_POR_RODADA = 15                 # cada leitura de PDF leva de 10 a 60 s
TIPOS = ("application/pdf", "image/jpeg", "image/png", "image/webp", "image/gif")
RE_RESPOSTA = re.compile(r"^\s*(re|res|resp)\s*:", re.I)
SITUACOES_OK = {"criado", "ja_existia", "repetido", "sem_cliente", "manual", "ignorado"}


def _cabecalho(msg, nome):
    for h in msg.get("payload", {}).get("headers", []):
        if h["name"].lower() == nome.lower():
            return h["value"]
    return ""


def remetentes_da_busca(busca):
    """Os enderecos do 'from:' da busca; o e-mail de outro remetente e ignorado
    mesmo que a busca o traga (ex.: resposta encaminhada)."""
    return [x.strip("\"'()").lower() for x in re.findall(r"from:\(?([^\s)]+)", busca or "", re.I)]


def _partes(parte):
    yield parte
    for p in parte.get("parts", []) or []:
        yield from _partes(p)


def anexos_da_mensagem(svc, msg):
    """[(nome, mime, base64 padrao)] e a lista do que ficou de fora."""
    anexos, fora, total = [], [], 0
    for p in _partes(msg.get("payload", {})):
        nome = p.get("filename") or ""
        mime = (p.get("mimeType") or "").lower()
        corpo = p.get("body") or {}
        if not nome:
            continue
        if mime == "application/octet-stream" and nome.lower().endswith(".pdf"):
            mime = "application/pdf"
        if mime not in TIPOS:
            continue
        tam = int(corpo.get("size") or 0)
        if total + tam > MAX_TOTAL:
            fora.append({"nome": nome, "motivo": "anexo acima do limite de 20 MB por e-mail"})
            continue
        dados = corpo.get("data")
        if not dados and corpo.get("attachmentId"):
            dados = svc.users().messages().attachments().get(
                userId="me", messageId=msg["id"], id=corpo["attachmentId"]).execute().get("data", "")
        if not dados:
            continue
        cru = base64.urlsafe_b64decode(dados + "=" * (-len(dados) % 4))
        total += len(cru)
        anexos.append({"nome": nome, "mime": mime, "base64": base64.b64encode(cru).decode("ascii")})
    return anexos, fora


def _id_etiqueta(svc, nome):
    for l in svc.users().labels().list(userId="me").execute().get("labels", []):
        if l["name"] == nome:
            return l["id"]
    return svc.users().labels().create(
        userId="me", body={"name": nome, "labelListVisibility": "labelShow",
                           "messageListVisibility": "show"}).execute()["id"]


def _data_br(iso):
    return "/".join(reversed(iso.split("-"))) if iso else ""


def linha_aviso(r, assunto):
    """Uma linha no Telegram por e-mail que pede atencao (None = nao avisa)."""
    e = lambda s: html.escape(str(s or ""))
    s = r.get("situacao")
    if s == "criado":
        prazo = (f"prazo {_data_br(r.get('prazo'))} na Agenda" if r.get("prazo_na_agenda")
                 else f"prazo {_data_br(r.get('prazo'))} (NAO entrou na Agenda: lancar a mao)" if r.get("prazo")
                 else "prazo em dias: lancar a mao" if r.get("prazo_texto") else "prazo nao identificado: conferir o PDF")
        return (f"🏛️ <b>Procon: caso nº {e(r.get('caso_id'))} criado</b> · {e(r.get('orgao'))} · "
                f"{e(r.get('consumidor'))} · {e(r.get('cliente'))} · {prazo}")
    if s == "ja_existia":
        return (f"🏛️ Procon: já existia (caso nº {e(r.get('caso_id'))}), anotado no caso · "
                f"{e(r.get('orgao'))} · {e(r.get('consumidor'))}")
    if s == "sem_cliente":
        return (f"🏛️ <b>Procon SEM CLIENTE no FaceJud: cadastrar à mão</b> · {e(r.get('orgao'))} · "
                f"{e(r.get('empresa'))} · {e(r.get('consumidor'))}")
    if s == "manual":
        return f"🏛️ <b>Procon: cadastrar à mão</b> ({e(r.get('motivo'))}) · {e(assunto[:90])}"
    return None


def procon_para_facejud(svc, dry_run, enviar_telegram):
    busca = os.environ.get("PROCON_BUSCA", "").strip()
    url = os.environ.get("FACEJUD_PROCON_URL", "").strip()
    token = os.environ.get("FACEJUD_PROCON_TOKEN", "").strip()
    if not busca or (not dry_run and not (url and token)):
        print("Procon: faltam PROCON_BUSCA/FACEJUD_PROCON_URL/FACEJUD_PROCON_TOKEN, etapa pulada.")
        return
    quem = remetentes_da_busca(busca)
    id_procon = None if dry_run else _id_etiqueta(svc, L_PROCON)
    achadas = svc.users().messages().list(userId="me", q=busca, maxResults=100).execute().get("messages", [])
    conta = {"busca": len(achadas), "ja_etiquetadas": 0, "respostas": 0, "outro_remetente": 0, "erro": 0}
    avisos, feitas = [], 0
    for m in reversed(achadas):                      # do mais antigo ao mais novo
        full = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
        if id_procon and id_procon in full.get("labelIds", []):
            conta["ja_etiquetadas"] += 1
            continue
        assunto = _cabecalho(full, "Subject")
        remetente = _cabecalho(full, "From")
        if RE_RESPOSTA.match(assunto):
            conta["respostas"] += 1
            continue
        if quem and not any(q in remetente.lower() for q in quem):
            conta["outro_remetente"] += 1
            continue
        if feitas >= MAX_POR_RODADA:
            break                                    # o resto fica para a proxima hora
        feitas += 1
        anexos, fora = anexos_da_mensagem(svc, full)
        if dry_run:
            tam = sum(len(a["base64"]) for a in anexos) * 3 // 4
            print(f"Procon (simulacao): {assunto[:60]!r} · {len(anexos)} anexo(s) PDF/imagem, "
                  f"{tam // 1024} KB" + (f", {len(fora)} fora do limite" if fora else "") + " · iria ao FaceJud")
            continue
        corpo = {"message_id": m["id"], "assunto": assunto, "remetente": remetente,
                 "data": _cabecalho(full, "Date"), "texto": html.unescape(full.get("snippet", "")),
                 "anexos": anexos, "anexos_omitidos": fora}
        try:
            r = requests.post(url, json=corpo, headers={"Authorization": f"Bearer {token}"}, timeout=300)
            resp = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        except (requests.RequestException, ValueError) as e:
            conta["erro"] += 1
            print("Procon: FaceJud fora, tento na proxima rodada:", type(e).__name__)
            continue
        situacao = resp.get("situacao")
        if r.status_code != 200 or situacao not in SITUACOES_OK:
            conta["erro"] += 1                       # sem etiqueta: volta na proxima rodada
            print("Procon: FaceJud respondeu", r.status_code, str(resp.get("erro", ""))[:150])
            continue
        svc.users().messages().modify(userId="me", id=m["id"], body={"addLabelIds": [id_procon]}).execute()
        conta[situacao] = conta.get(situacao, 0) + 1
        aviso = linha_aviso(resp, assunto)
        if aviso:
            avisos.append(aviso)
    print("Procon:", ", ".join(f"{k} {v}" for k, v in conta.items()))
    if avisos and not dry_run:
        enviar_telegram("\n".join(avisos)[:3900])


if __name__ == "__main__":
    # Rodada so desta etapa (no PC): DRY_RUN=1 so mostra, nada muda e nada e enviado.
    import triagem
    procon_para_facejud(triagem.conectar_gmail(), triagem.DRY_RUN, triagem._post_telegram)
