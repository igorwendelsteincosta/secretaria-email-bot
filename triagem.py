"""
Triador de e-mails do Igor. Le a caixa, classifica, etiqueta e manda boletim
no Telegram. Roda no GitHub Actions 4x/dia. Nao usa o conector do Claude.

Regras espelham ../regras-de-triagem.md. Um e-mail recebe exatamente UMA das
etiquetas (🔴 / 🟡 / 🏦 / 📰 / ⚪). Ter uma delas = ja foi triado (nao reprocessa).
"""

import os
import re
import json
import html
import pathlib
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

# No PC, le as chaves de config_local.json (nunca vai para o GitHub).
# No GitHub Actions, as chaves vem dos Secrets (variaveis de ambiente).
_cfg = pathlib.Path(__file__).with_name("config_local.json")
if _cfg.exists():
    for _k, _v in json.loads(_cfg.read_text(encoding="utf-8")).items():
        os.environ.setdefault(_k, str(_v))

# ---------- Credenciais (vem dos Secrets do GitHub) ----------
CLIENT_ID = os.environ["GMAIL_CLIENT_ID"]
CLIENT_SECRET = os.environ["GMAIL_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["GMAIL_REFRESH_TOKEN"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
NOME_BLOCO = os.environ.get("NOME_BLOCO", "Boletim")  # ex.: "09h (madrugada)"
# DRY_RUN=1 -> so classifica e manda boletim; NAO etiqueta nem marca como lido.
DRY_RUN = os.environ.get("DRY_RUN", "") in ("1", "true", "True")
# MODO: "boletim" (4x/dia, triagem completa) ou "prazos" (de hora em hora, so
# procura prazo judicial e manda alerta imediato).
MODO = os.environ.get("MODO", "boletim").lower()

# Nomes especificos do negocio (ex.: clientes) NAO ficam no codigo, para o repo
# poder ser publico sem revelar com quem o Igor trabalha. Eles vem de um Secret
# privado (LISTAS_EXTRA), um JSON tipo {"importantes": ["nome1", "nome2"]}.
LISTAS_EXTRA = json.loads(os.environ.get("LISTAS_EXTRA", "{}") or "{}")


def _com_extra(base, chave):
    """Junta ao padrao base os termos privados de LISTAS_EXTRA[chave]."""
    extra = LISTAS_EXTRA.get(chave, [])
    return base + "|" + "|".join(re.escape(x) for x in extra) if extra else base

# ---------- Nomes das etiquetas ----------
L_PRAZO = "⚖️ Prazo judicial"
L_ACAO = "🔴 Ação necessária"
L_COBRANCA = "🟡 Cobrança"
L_TRANSACAO = "🏦 Transações bancárias"
L_ALERTAS = "📰 Alertas de conteúdo"
L_RUIDO = "⚪ Ruído"
TODAS_ETIQUETAS = (L_PRAZO, L_ACAO, L_COBRANCA, L_TRANSACAO, L_ALERTAS, L_RUIDO)

# ---------- Regras de classificacao ----------
# A ordem em classificar() importa. Remetente decide antes do conteudo em
# alguns casos (Google Alerts, Jusbrasil) para nao cair no 🔴 por engano.

# Google Alerts -> 📰 (bloco separado, filtros de conteudo que o Igor criou)
RE_ALERTAS = re.compile(r"googlealerts-noreply@google|google alerts", re.I)

# Jusbrasil -> 🟡 (informativo do dia a dia, o Igor pediu amarelo)
RE_JUSBRASIL = re.compile(r"jusbrasil\.com\.br", re.I)

# Seguranca de conta: NUNCA marcar como lido; entra como 🔴.
RE_SEGURANCA = re.compile(
    r"suspens|bloque|desativ|conta restrita|login|novo dispositivo|"
    r"acesso suspeito|tentativa de acesso|nova senha|alter(ar|ada) senha|"
    r"verifica(r|ção) de seguran|new sign-?in|was accessed|som foi reproduzido|"
    r"buscar iphone|find my", re.I)

# Prazo judicial -> ⚖️ (intimacao, citacao, tribunais, DJEN, audiencia...)
RE_PRAZO = re.compile(_com_extra(
    r"\bpje\b|e-?proc|projudi|e-?saj|\besaj\b|intima(ç|c)|cita(ç|c)ão|citado|"
    r"penhora|mandado|audi(ê|e)ncia|despacho|senten(ç|c)a|ac(ó|o)rd(ã|a)o|"
    r"ato ordinat(ó|o)rio|precat(ó|o)ria|embargos|contesta(ç|c)ão|r(é|e)plica|"
    r"tribunal|\btjrs\b|\btj[a-z]{2}\b|\btrf\b|\btst\b|\btrt\b|\bstj\b|\bstf\b|"
    r"\btse\b|\btre\b|di(á|a)rio (oficial|da justi(ç|c)a|eletr)|\bdjen\b|\bdje\b|"
    r"oficial de justi(ç|c)a|processo n|autos n", "juridico"), re.I)

# Outras acoes urgentes (nao sao prazo judicial) -> 🔴
# Os nomes do negocio (clientes/parceiros) vem de LISTAS_EXTRA["importantes"].
RE_ACAO = re.compile(_com_extra(
    r"notifica(ç|c)(ã|a)o|contranotifica|extrajudicial", "importantes"), re.I)

# Transacoes bancarias -> 🏦 (PIX, comprovantes, movimentacao; NAO e cobranca)
RE_TRANSACAO = re.compile(
    r"pix realizado|pix recebido|pix enviado|pagamento pix|comprovante|"
    r"transfer(ê|e)ncia realizada|ted realizada|doc realizado|"
    r"pagamento realizado|d(é|e)bito em conta|dep(ó|o)sito recebido|"
    r"saldo dispon", re.I)

# Financeiro / cobranca -> 🟡 (o que eu posso estar devendo + NF do dia a dia)
RE_COBRANCA = re.compile(
    r"boleto|fatura|cobran(ç|c)a|vencimento|segunda via|2(ª|a) via|em atraso|"
    r"pagamento pendente|conta a pagar|nota fiscal|\bnfe\b|nf-e|anuidade|"
    r"tributo|imposto|darf|\bdam\b|mensalidade|assinatura vence", re.I)

# Ruido (redes sociais / marketing) -> ⚪ (etiquetar + marcar lido)
# Remetentes de marketing extras (privados) podem vir em LISTAS_EXTRA["ruido"].
RE_RUIDO_REMETENTE = re.compile(_com_extra(
    r"facebookmail\.com|instagram|linkedin\.com|twitter|x\.com|tiktok|"
    r"voeazul-news|info\.havanlojas|mkt\.finclass|duolingo|reply\.com\.br|"
    r"mercadoliv|mercadolib|motogp|sermaiscriativo|relacionamento@|"
    r"news@|newsletter|marketing@|noreply@.*(promo|oferta|news)", "ruido"), re.I)
RE_RUIDO_ASSUNTO = re.compile(
    r"descadastre|unsubscribe|oferta|promo(ç|c)ão|cupom|desconto|economiz|"
    r"nova foto|lembran(ç|c)a|memories|nova conex|newsletter|black|novidade|"
    r"aproveite|imperd|m(ê|e)s especial|formas de economizar", re.I)


def classificar(remetente, assunto, previa):
    """Retorna (etiqueta, marcar_lido, motivo)."""
    texto = f"{assunto} {previa}".lower()
    rem = remetente.lower()

    if RE_ALERTAS.search(rem) or RE_ALERTAS.search(texto):
        return L_ALERTAS, False, "alerta de conteúdo (Google Alerts)"
    if RE_JUSBRASIL.search(rem):
        return L_COBRANCA, False, "Jusbrasil (informativo)"
    if RE_SEGURANCA.search(texto) or RE_SEGURANCA.search(rem):
        return L_ACAO, False, "segurança de conta"
    # Juridico vem ANTES de ruido: um e-mail de processo nunca pode ser tratado
    # como ruido e marcado como lido por engano.
    if RE_PRAZO.search(texto) or RE_PRAZO.search(rem):
        return L_PRAZO, False, "prazo judicial"
    if RE_ACAO.search(texto) or RE_ACAO.search(rem):
        return L_ACAO, False, "ação (notificação/documento)"
    # Ruido de marketing: pega ate banco que so vende (ex.: "tres formas de
    # economizar" do Inter, que nao e transacao nem cobranca).
    if RE_RUIDO_ASSUNTO.search(texto) or RE_RUIDO_REMETENTE.search(rem):
        return L_RUIDO, True, "ruído"
    if RE_TRANSACAO.search(texto):
        return L_TRANSACAO, False, "transação bancária"
    if RE_COBRANCA.search(texto) or RE_COBRANCA.search(rem):
        return L_COBRANCA, False, "cobrança/financeiro"
    return None, False, "não classificado"  # deixa sem etiqueta p/ revisar


# ---------- Gmail ----------
def conectar_gmail():
    cred = Credentials(
        None,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/gmail.modify"],
    )
    return build("gmail", "v1", credentials=cred)


def garantir_etiquetas(svc):
    """Cria as etiquetas se nao existirem. Retorna {nome: id}."""
    existentes = {l["name"]: l["id"] for l in
                  svc.users().labels().list(userId="me").execute().get("labels", [])}
    mapa = {}
    for nome in TODAS_ETIQUETAS:
        if nome in existentes:
            mapa[nome] = existentes[nome]
        else:
            novo = svc.users().labels().create(
                userId="me",
                body={"name": nome, "labelListVisibility": "labelShow",
                      "messageListVisibility": "show"}).execute()
            mapa[nome] = novo["id"]
    return mapa


def cabecalho(msg, nome):
    for h in msg["payload"].get("headers", []):
        if h["name"].lower() == nome.lower():
            return h["value"]
    return ""


def rodar():
    svc = conectar_gmail()
    if DRY_RUN:
        ids_etiqueta, ids_nossos = {}, set()
    else:
        ids_etiqueta = garantir_etiquetas(svc)
        ids_nossos = set(ids_etiqueta.values())

    # Pega e-mails da caixa dos ultimos 3 dias ainda nao triados.
    resp = svc.users().messages().list(
        userId="me", q="in:inbox newer_than:3d", maxResults=100).execute()
    mensagens = resp.get("messages", [])

    prazo, acao, cobranca, transacao, alertas, revisar = [], [], [], [], [], []
    n_ruido = 0

    for m in mensagens:
        full = svc.users().messages().get(
            userId="me", id=m["id"], format="metadata",
            metadataHeaders=["From", "Subject"]).execute()
        rotulos = set(full.get("labelIds", []))
        if rotulos & ids_nossos:
            continue  # ja triado numa rodada anterior

        remetente = cabecalho(full, "From")
        assunto = cabecalho(full, "Subject")
        previa = full.get("snippet", "")

        etiqueta, marcar_lido, motivo = classificar(remetente, assunto, previa)

        # Na varredura horaria (MODO=prazos), so mexe em prazo judicial.
        # O resto fica intacto para o boletim 4x/dia cuidar.
        if MODO == "prazos" and etiqueta != L_PRAZO:
            continue
        if etiqueta is None:
            revisar.append((remetente, assunto))
            continue

        if not DRY_RUN:
            add = [ids_etiqueta[etiqueta]]
            remove = ["UNREAD"] if marcar_lido else []
            svc.users().messages().modify(
                userId="me", id=m["id"],
                body={"addLabelIds": add, "removeLabelIds": remove}).execute()

        if etiqueta == L_PRAZO:
            prazo.append((remetente, assunto, motivo))
        elif etiqueta == L_ACAO:
            acao.append((remetente, assunto, motivo))
        elif etiqueta == L_COBRANCA:
            cobranca.append((remetente, assunto, motivo))
        elif etiqueta == L_TRANSACAO:
            transacao.append((remetente, assunto, motivo))
        elif etiqueta == L_ALERTAS:
            alertas.append((remetente, assunto, motivo))
        else:
            n_ruido += 1

    if MODO == "prazos":
        if prazo:                       # so avisa se ha prazo NOVO nesta hora
            enviar_alerta_prazo(prazo)
    else:
        enviar_boletim(prazo, acao, cobranca, transacao, alertas, revisar, n_ruido)

    # Robo do Procon (procon.py): so na varredura de hora em hora, para nunca
    # rodar duas vezes ao mesmo tempo com o boletim. Falha aqui nao derruba o
    # alerta de prazo (que ja saiu) nem a vigia.
    if MODO == "prazos":
        try:
            from procon import procon_para_facejud
            procon_para_facejud(svc, DRY_RUN, _post_telegram)
        except Exception as e:  # noqa: BLE001
            print("Procon: etapa falhou, tento na proxima rodada:", type(e).__name__)

    vigiar(svc)


# ---------- Vigia de e-mail (aviso no WhatsApp) ----------
# Casos que o Igor pediu para acompanhar. Cada caso e um e-mail de comando
# que a propria conta manda para si, fora do codigo publico:
#   assunto "VIGIA: <nome> | <busca Gmail>"   liga a vigia
#   assunto "VIGIA FIM: <nome>"               desliga
# Cada e-mail achado pela busca vira um aviso no grupo VIGIA_GRUPO pelo GooAds
# Assistente (W-API) e ganha a etiqueta L_VIGIA, para nao repetir.
VIGIA_GRUPO = os.environ.get("VIGIA_GRUPO", "")
WAPI_INSTANCIA = os.environ.get("WAPI_INSTANCIA", "")
WAPI_TOKEN = os.environ.get("WAPI_TOKEN", "")
L_VIGIA = "🔔 Vigia avisado"


def ler_vigias(svc):
    """Monta a lista de vigias a partir dos e-mails de comando, do mais antigo
    ao mais novo, para que um FIM posterior desligue a vigia."""
    resp = svc.users().messages().list(
        userId="me", q='subject:"VIGIA" newer_than:365d', maxResults=100).execute()
    comandos = []
    for m in resp.get("messages", []):
        full = svc.users().messages().get(
            userId="me", id=m["id"], format="metadata",
            metadataHeaders=["Subject"]).execute()
        comandos.append((int(full.get("internalDate", 0)), cabecalho(full, "Subject").strip()))
    vigias = {}
    for _, assunto in sorted(comandos):
        fim = re.match(r"VIGIA FIM:\s*(.+)$", assunto, re.I)
        liga = re.match(r"VIGIA:\s*(.+?)\s*\|\s*(.+)$", assunto, re.I)
        if fim:
            vigias.pop(fim.group(1).strip().lower(), None)
        elif liga:
            vigias[liga.group(1).strip().lower()] = {
                "nome": liga.group(1).strip(), "consulta": liga.group(2).strip()}
    return list(vigias.values())


def _id_etiqueta(svc, nome):
    for l in svc.users().labels().list(userId="me").execute().get("labels", []):
        if l["name"] == nome:
            return l["id"]
    return svc.users().labels().create(
        userId="me", body={"name": nome, "labelListVisibility": "labelShow",
                           "messageListVisibility": "show"}).execute()["id"]


def _whatsapp_grupo(grupo, texto):
    r = requests.post(
        "https://api.w-api.app/v1/message/send-text",
        params={"instanceId": WAPI_INSTANCIA},
        headers={"Authorization": f"Bearer {WAPI_TOKEN}"},
        json={"phone": grupo, "message": texto}, timeout=30)
    if not r.ok:
        print("ERRO W-API:", r.status_code, r.text[:300])
    r.raise_for_status()


def vigiar(svc):
    if not (WAPI_INSTANCIA and WAPI_TOKEN and VIGIA_GRUPO):
        print("Vigia: faltam WAPI_INSTANCIA/WAPI_TOKEN/VIGIA_GRUPO, nada enviado.")
        return
    vigias = ler_vigias(svc)
    if not vigias:
        return
    id_vigia = None if DRY_RUN else _id_etiqueta(svc, L_VIGIA)
    for v in vigias:
        resp = svc.users().messages().list(
            userId="me", q=f"({v['consulta']}) -in:sent -subject:VIGIA",
            maxResults=20).execute()
        for m in reversed(resp.get("messages", [])):
            full = svc.users().messages().get(
                userId="me", id=m["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"]).execute()
            if id_vigia and id_vigia in full.get("labelIds", []):
                continue  # ja avisado
            texto = (
                "Pessoal, aqui é o assistente de IA do Dr. Igor.\n\n"
                f"🔔 *Chegou e-mail no caso acompanhado: {v['nome']}*\n\n"
                f"*De:* {cabecalho(full, 'From')}\n"
                f"*Assunto:* {cabecalho(full, 'Subject')}\n"
                f"*Data:* {cabecalho(full, 'Date')}\n\n"
                f"_{html.unescape(full.get('snippet', ''))[:400]}_")
            if DRY_RUN:
                print("VIGIA (simulacao):\n" + texto)
                continue
            try:
                _whatsapp_grupo(VIGIA_GRUPO, texto)
            except requests.RequestException as e:
                # WhatsApp fora (ex.: assinatura da W-API vencida) nao pode
                # derrubar o boletim nem o alerta de prazo. O e-mail fica sem
                # a etiqueta e e tentado de novo na proxima rodada. O aviso no
                # Telegram sai so nos 4 boletins do dia, para nao virar spam.
                print("Vigia: WhatsApp falhou, tento na proxima rodada:", e)
                if MODO != "prazos":
                    _post_telegram(
                        "⚠️ <b>Vigia de e-mail parada</b>\n"
                        f"Chegou e-mail do caso <b>{html.escape(v['nome'])}</b>, "
                        "mas o WhatsApp (W-API) recusou o envio. "
                        "Confira a assinatura da instancia na W-API.")
                return
            svc.users().messages().modify(
                userId="me", id=m["id"], body={"addLabelIds": [id_vigia]}).execute()


# ---------- Telegram ----------
def linha(rem, assunto):
    rem_curto = re.sub(r".*<|>.*", "", rem)[:40]
    return f"• <b>{html.escape(assunto[:90])}</b>\n  <i>{html.escape(rem_curto)}</i>"


def _secao(partes, emoji, nome, itens, mostrar_vazio=True):
    if not itens and not mostrar_vazio:
        return
    partes.append(f"\n{emoji} <b>{nome} ({len(itens)})</b>")
    partes += [linha(r, a) for r, a, *_ in itens] or ["  (nada)"]


def enviar_alerta_prazo(itens):
    """Alerta imediato (fora dos boletins) quando chega prazo judicial novo."""
    linhas = ["⚖️🚨 <b>NOVO PRAZO JUDICIAL</b>",
              "<i>Confira a contagem no processo. Etiquetado como ⚖️ no Gmail.</i>"]
    for r, a, *_ in itens:
        linhas.append(linha(r, a))
    _enviar_em_blocos(linhas)


def enviar_boletim(prazo, acao, cobranca, transacao, alertas, revisar, n_ruido):
    titulo = NOME_BLOCO + (" [SIMULAÇÃO, nada foi alterado]" if DRY_RUN else "")
    partes = [f"📬 <b>{html.escape(titulo)}</b>"]

    _secao(partes, "⚖️", "Prazo judicial", prazo)
    _secao(partes, "🔴", "Ação necessária", acao)
    _secao(partes, "🟡", "Cobrança", cobranca)
    _secao(partes, "🏦", "Transações bancárias", transacao)
    _secao(partes, "📰", "Alertas de conteúdo", alertas, mostrar_vazio=False)

    if revisar:
        partes.append(f"\n⚠️ <b>Revisar manualmente ({len(revisar)})</b>")
        partes += [linha(r, a) for r, a in revisar]

    verbo = "seria marcado como lido" if DRY_RUN else "marcado como lido"
    partes.append(f"\n⚪ Ruído {verbo}: {n_ruido}")

    _enviar_em_blocos(partes)


def _post_telegram(texto):
    r = requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": texto,
              "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=30)
    if not r.ok:
        print("ERRO Telegram:", r.status_code, r.text)
    r.raise_for_status()


def _enviar_em_blocos(linhas):
    """Telegram corta mensagem acima de ~4096 chars. Envia em blocos de 3500."""
    buf = ""
    for ln in linhas:
        if len(buf) + len(ln) + 1 > 3500:
            _post_telegram(buf)
            buf = ""
        buf += ("\n" if buf else "") + ln
    if buf:
        _post_telegram(buf)


if __name__ == "__main__":
    rodar()
