"""
Recebe comandos de TEXTO no Telegram e executa no Gmail (arquivar / marcar lido).
Roda no GitHub Actions em intervalo curto. So obedece ao Igor (chat_id fixo).

SEGURANCA: nunca arquiva nem marca como lido um e-mail com etiqueta
⚖️ Prazo judicial ou 🔴 Ação necessária. Essas ficam sempre intactas.
"""

import os
import re
import json
import time
import requests
from triagem import (conectar_gmail, garantir_etiquetas,
                     TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, _post_telegram,
                     L_PRAZO, L_ACAO, L_COBRANCA, L_TRANSACAO, L_ALERTAS, L_RUIDO)

API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

# palavras que apontam para uma categoria (etiqueta)
CATEGORIAS = {
    "ruido": L_RUIDO, "ruído": L_RUIDO, "lixo": L_RUIDO,
    "cobranca": L_COBRANCA, "cobrança": L_COBRANCA, "boleto": L_COBRANCA,
    "transac": L_TRANSACAO, "banco": L_TRANSACAO,
    "alerta": L_ALERTAS,
}
PROTEGIDAS = {L_PRAZO, L_ACAO}  # o comando NUNCA mexe nestas

AJUDA = (
    "🤖 Entendo comandos assim:\n"
    "• <b>arquivar Azul</b> — arquiva e-mails que casam com 'Azul'\n"
    "• <b>lido Nubank</b> — marca como lido os do 'Nubank'\n"
    "• <b>arquivar ruído de hoje</b> — arquiva o que está em ⚪ hoje\n"
    "• <b>lido cobrança de hoje</b> — marca como lido os 🟡 de hoje\n\n"
    "Eu nunca arquivo nem marco lido um ⚖️ prazo ou 🔴 ação."
)


def interpretar(texto):
    """Texto -> plano de acao, ou None se nao for comando."""
    t = texto.lower().strip()
    arq = bool(re.search(r"arquiv", t))
    lido = bool(re.search(r"\blid[oa]\b|como lido|marcar? lido|marcar? como lid", t))
    if not (arq or lido):
        return None
    hoje = "hoje" in t
    categoria = next((lab for chave, lab in CATEGORIAS.items() if chave in t), None)
    limpa = re.sub(
        r"arquiv\w*|\blid[oa]\b|marcar?|como|\bde\b|\bdo\b|\bda\b|hoje|todos?|"
        r"todas?|\bos\b|\bas\b|\bo\b|\ba\b|\be\b|\bcom\b|email\w*|e-?mail\w*|"
        r"mensage\w*|ru[ií]do|lixo|cobran\w*|boleto|transac\w*|banco|alerta\w*",
        " ", t)
    keyword = " ".join(limpa.split()).strip()
    return {"arq": arq, "lido": lido, "hoje": hoje,
            "categoria": categoria, "keyword": keyword}


def executar(svc, ids, cmd):
    """Aplica o comando. Retorna (status, quantidade)."""
    if not cmd["categoria"] and not cmd["keyword"]:
        return ("vago", 0)

    q = "in:inbox"
    if cmd["hoje"]:
        q += " newer_than:2d"
    if cmd["keyword"]:
        q += " " + cmd["keyword"]

    msgs = svc.users().messages().list(
        userId="me", q=q, maxResults=100).execute().get("messages", [])

    cat_id = ids.get(cmd["categoria"]) if cmd["categoria"] else None
    protegidas = {ids[l] for l in PROTEGIDAS if l in ids}
    remove = (["INBOX"] if cmd["arq"] else []) + (["UNREAD"] if cmd["lido"] else [])

    n = 0
    for m in msgs:
        full = svc.users().messages().get(
            userId="me", id=m["id"], format="minimal").execute()
        labs = set(full.get("labelIds", []))
        if labs & protegidas:
            continue                       # nunca mexe em prazo/acao
        if cat_id and cat_id not in labs:
            continue                       # categoria pedida nao bate
        svc.users().messages().modify(
            userId="me", id=m["id"], body={"removeLabelIds": remove}).execute()
        n += 1
    return ("ok", n)


def grupo_marketing():
    """Id do grupo de marketing, do Secret CONFIG_MARKETING. None se nao houver."""
    try:
        return str(json.loads(os.environ.get("CONFIG_MARKETING") or "{}").get("chat_id") or "") or None
    except ValueError:
        return None


def e_relatorio(texto):
    """/relatorio, tambem na forma /relatorio@nome_do_bot que o Telegram usa em grupo."""
    primeira = (texto.strip().split() or [""])[0].lower()
    return primeira.split("@")[0] in ("/relatorio", "/relatório")


def relatorio_sob_demanda(chat_id):
    """Manda o boletim das campanhas agora. Import tardio: se o Meta falhar,
    os comandos de e-mail seguem funcionando."""
    try:
        import campanha
        campanha.enviar_boletins(sob_demanda=True)
    except Exception as e:
        requests.post(f"{API}/sendMessage", json={
            "chat_id": chat_id, "parse_mode": "HTML",
            "text": f"⚠️ O /relatorio falhou: {str(e)[:200]}"}, timeout=30)


def get_updates(offset=None):
    p = {"timeout": 0}
    if offset:
        p["offset"] = offset
    r = requests.get(f"{API}/getUpdates", params=p, timeout=30)
    r.raise_for_status()
    return r.json().get("result", [])


def main():
    updates = get_updates()
    if not updates:
        return
    svc = ids = None                       # Gmail so conecta se houver comando de e-mail
    marketing = grupo_marketing()
    agora = time.time()
    ultimo = 0
    relatorio_pedido = False

    for u in updates:
        ultimo = max(ultimo, u["update_id"])
        msg = u.get("message") or u.get("edited_message") or {}
        chat = str(msg.get("chat", {}).get("id"))
        if agora - msg.get("date", 0) > 1800:
            continue                       # ignora mensagem velha (backlog)
        texto = msg.get("text", "")
        if not texto:
            continue

        # Grupo de marketing: so o /relatorio, e so se quem pede for o Igor.
        if marketing and chat == marketing:
            if e_relatorio(texto) and str(msg.get("from", {}).get("id")) == str(TELEGRAM_CHAT_ID):
                relatorio_pedido = True    # varios pedidos no mesmo ciclo viram um envio
            continue

        if chat != str(TELEGRAM_CHAT_ID):
            continue                       # so obedece ao Igor
        if svc is None:
            svc = conectar_gmail()
            ids = garantir_etiquetas(svc)

        cmd = interpretar(texto)
        if cmd is None:
            _post_telegram(AJUDA)
            continue
        status, n = executar(svc, ids, cmd)
        if status == "vago":
            _post_telegram("Preciso de um alvo. Ex.: 'arquivar Azul' ou "
                           "'lido ruído de hoje'.")
            continue
        verbos = [v for v in [("arquivei" if cmd["arq"] else ""),
                              ("marquei como lido" if cmd["lido"] else "")] if v]
        _post_telegram(f"✅ {' e '.join(verbos).capitalize()}: {n} e-mail(s).")

    if ultimo:
        get_updates(offset=ultimo + 1)     # confirma p/ nao reprocessar
    if relatorio_pedido:
        relatorio_sob_demanda(marketing)


if __name__ == "__main__":
    main()
