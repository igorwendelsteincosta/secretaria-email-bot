"""
Boletim da campanha do Meta no Telegram, a cada 6 horas (00h, 06h, 12h e 18h BRT).

Só LÊ a conta de anúncios (token de usuário de sistema com ads_read). Não cria,
não edita, não pausa nada. Conta fixa: Quevedo&Luz Advogados, 28885046194431753.

Pedido do Igor em 16/09/2026: "Quero receber no meu telegram a cada 6h o
resultado da campanha".

Variáveis (Secrets do GitHub, ou config_local.json no PC):
    META_ADS_TOKEN, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
    TELEGRAM_CHAT_ID_MARKETING (grupo Assistente de Marketing; tem prioridade)
    DRY_RUN=1 imprime a mensagem em vez de enviar.
"""

import os
import json
import html
import pathlib
import datetime as dt

import requests

_cfg = pathlib.Path(__file__).with_name("config_local.json")
if _cfg.exists():
    for _k, _v in json.loads(_cfg.read_text(encoding="utf-8")).items():
        os.environ.setdefault(_k, str(_v))

META_TOKEN = os.environ["META_ADS_TOKEN"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
# Destino: o grupo "Assistente de Marketing" (pedido do Igor em 21/09/2026), e nao o
# chat da Secretaria de E-mails. Sem a variavel propria, cai no chat padrao.
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID_MARKETING") or os.environ["TELEGRAM_CHAT_ID"]
DRY_RUN = os.environ.get("DRY_RUN", "") in ("1", "true", "True")

GRAPH = "https://graph.facebook.com/v23.0"   # conferir a versão se o Meta devolver erro de versão
CONTA = "28885046194431753"                  # só esta conta, nunca outra (regra do Igor)
FUSO = dt.timezone(dt.timedelta(hours=-3))  # Brasília; sem horário de verão desde 2019

# Campanhas acompanhadas. Para incluir outra, acrescentar aqui.
# Lead: o mesmo "Leads" que o conector do Meta mostra (evento Lead atribuido aos
# anuncios da campanha). A conversao personalizada "Lead VR-BM" (899538866353225)
# nao aparece na lista da conta em 21/09/2026, entao o boletim nao depende dela.
LEAD_PADRAO = ("lead", "offsite_conversion.fb_pixel_lead")

CAMPANHAS = [
    {
        "id": "120252189773860506",
        "apelido": "Vale-refeição militar (VR-MIL)",
        "lancamento": "15/09/2026",
        "triagem": "offsite_conversion.custom.1581863286760746",  # Triagem VR-BM
        "lead": LEAD_PADRAO,
        # Teto de custo por lead REAL, da PLANILHA-semanal (1 em 10 e 2 em 10).
        "teto_lead_real": (13.52, 27.04),
    },
    {
        "id": "120252251045730506",
        "apelido": "Isenção IRPF militar do Exército (IRPF-EB)",
        "lancamento": "18/09/2026",
        "triagem": "offsite_conversion.custom.1718657522563052",  # Triagem IRPF-EB
        "lead": LEAD_PADRAO,
        "teto_lead_real": None,  # teto ainda nao definido pelo Igor: sem alerta de custo
    },
]

IMPOSTO = 1.1383  # 13,83% repassados pela Meta desde 01/01/2026; o painel mostra sem


def graph(caminho, **params):
    params["access_token"] = META_TOKEN
    r = requests.get(f"{GRAPH}/{caminho}", params=params, timeout=60)
    dados = r.json()
    if "error" in dados:
        err = dados["error"]
        raise RuntimeError(f"Meta {err.get('code')}: {err.get('message', '')[:200]}")
    return dados


def acao(linha, tipo):
    """Valor da acao. `tipo` pode ser uma lista de nomes: vale o primeiro que existir,
    para nao somar o mesmo lead duas vezes."""
    tipos = (tipo,) if isinstance(tipo, str) else tuple(tipo)
    achados = {a.get("action_type"): a.get("value", 0) for a in (linha.get("actions", []) or [])}
    for t in tipos:
        if t in achados:
            return int(float(achados[t]))
    return 0


def moeda(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def resumo(linhas, camp):
    gasto = sum(float(l.get("spend", 0) or 0) for l in linhas)
    impr = sum(int(l.get("impressions", 0) or 0) for l in linhas)
    cliques = sum(acao(l, "link_click") for l in linhas)
    visitas = sum(acao(l, "landing_page_view") for l in linhas)
    triagens = sum(acao(l, camp["triagem"]) for l in linhas)
    leads = sum(acao(l, camp["lead"]) for l in linhas)
    return dict(gasto=gasto, impr=impr, cliques=cliques, visitas=visitas, triagens=triagens, leads=leads)


def bloco(titulo, r, detalhado=False):
    real = r["gasto"] * IMPOSTO
    linhas = [f"<b>{titulo}</b>",
              f"Gasto {moeda(r['gasto'])} (real {moeda(real)}) · {r['impr']} impressões",
              f"Cliques no link {r['cliques']} · visitas à página {r['visitas']}",
              f"Triagens {r['triagens']} · <b>Leads {r['leads']}</b>"]
    if detalhado:
        ctr = (r["cliques"] / r["impr"] * 100) if r["impr"] else 0
        extra = f"CTR do link {ctr:.2f}%".replace(".", ",")
        if r["triagens"]:
            extra += f" · custo por triagem {moeda(real / r['triagens'])}"
        if r["leads"]:
            extra += f" · custo por lead {moeda(real / r['leads'])}"
        linhas.append(extra)
    return "\n".join(linhas)


def boletim(camp, agora):
    cid = camp["id"]
    bruto = graph(cid, fields="effective_status").get("effective_status", "?")
    status = {"ACTIVE": "ativa", "PAUSED": "pausada", "CAMPAIGN_PAUSED": "pausada",
              "WITH_ISSUES": "com problema", "IN_PROCESS": "em processamento"}.get(bruto, bruto)
    campos = "spend,impressions,actions"

    acumulado = graph(f"{cid}/insights", fields=campos, date_preset="maximum").get("data", [])
    hoje = graph(f"{cid}/insights", fields=campos, date_preset="today").get("data", [])

    # Últimas 6 horas: breakdown por hora no fuso da conta, de ontem até hoje.
    ontem = (agora - dt.timedelta(days=1)).date().isoformat()
    por_hora = graph(f"{cid}/insights", fields=campos,
                     breakdowns="hourly_stats_aggregated_by_advertiser_time_zone",
                     time_range=json.dumps({"since": ontem, "until": agora.date().isoformat()}),
                     limit=100).get("data", [])
    inicio_janela = agora - dt.timedelta(hours=6)
    janela = []
    for l in por_hora:
        hora = int(l["hourly_stats_aggregated_by_advertiser_time_zone"][:2])
        quando = dt.datetime.fromisoformat(l["date_start"]).replace(hour=hora, tzinfo=FUSO)
        if inicio_janela <= quando < agora:
            janela.append(l)

    anuncios = graph(f"{cid}/insights", fields="ad_name," + campos, level="ad",
                     date_preset="maximum", limit=50).get("data", [])

    r6, rh, ra = resumo(janela, camp), resumo(hoje, camp), resumo(acumulado, camp)

    partes = [f"📊 <b>{html.escape(camp['apelido'])}</b> · {agora:%d/%m %Hh}",
              f"Status: {status}", "",
              bloco("Últimas 6h", r6), "",
              bloco("Hoje até agora", rh), "",
              bloco(f"Desde o lançamento ({camp['lancamento']})", ra, detalhado=True), "",
              "<b>Por anúncio (acumulado)</b>"]
    for l in sorted(anuncios, key=lambda x: -float(x.get("spend", 0) or 0)):
        partes.append(f"{html.escape(l.get('ad_name', '?'))}: {moeda(float(l.get('spend', 0) or 0))} · "
                      f"{acao(l, 'link_click')} cliques · triagens {acao(l, camp['triagem'])} · "
                      f"leads {acao(l, camp['lead'])}")

    alertas = []
    if bruto == "ACTIVE" and r6["impr"] == 0 and 8 <= agora.hour <= 23:
        alertas.append("sem nenhuma impressão nas últimas 6h com a campanha ativa")
    if ra["leads"] and camp["teto_lead_real"]:
        custo_real = ra["gasto"] * IMPOSTO / ra["leads"]
        minimo, meta = camp["teto_lead_real"]
        if custo_real > meta:
            alertas.append(f"custo por lead {moeda(custo_real)} acima até do teto da meta ({moeda(meta)})")
        elif custo_real > minimo:
            alertas.append(f"custo por lead {moeda(custo_real)}: só se paga fechando 2 em 10")
    if alertas:
        partes += ["", "⚠️ " + "\n⚠️ ".join(alertas)]
    partes += ["", "<i>Lead no Meta é envio de formulário. Conferir no Kommo, aba de leads recebidos.</i>"]
    return "\n".join(partes)


def enviar(texto, silencioso):
    if DRY_RUN:
        print(texto)
        return
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                      json={"chat_id": TELEGRAM_CHAT_ID, "text": texto, "parse_mode": "HTML",
                            "disable_web_page_preview": True, "disable_notification": silencioso},
                      timeout=30)
    if not r.ok:
        print("ERRO Telegram:", r.status_code, r.text[:300])
    r.raise_for_status()


def main():
    agora = dt.datetime.now(FUSO).replace(minute=0, second=0, microsecond=0)
    silencioso = agora.hour < 7  # o boletim da madrugada chega sem som
    for camp in CAMPANHAS:
        try:
            texto = boletim(camp, agora)
        except Exception as e:  # nunca deixa o erro mudo
            texto = f"⚠️ Boletim da campanha {html.escape(camp['apelido'])} falhou: {html.escape(str(e))}"
        enviar(texto, silencioso)


if __name__ == "__main__":
    main()
