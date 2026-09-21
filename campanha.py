"""
Boletim de campanhas do Meta no Telegram, a cada 6 horas (00h, 06h, 12h e 18h BRT),
e sob demanda pelo comando /relatorio (ver comandos.py).

So LE a conta de anuncios (token de usuario de sistema com ads_read). Nao cria,
nao edita, nao pausa nada.

Este repositorio e PUBLICO. Nada que identifique o anunciante fica no codigo:
conta, campanhas, conversoes, tetos de custo e o grupo de destino vem do Secret
CONFIG_MARKETING (JSON), no mesmo molde do LISTAS_EXTRA.

Variaveis (Secrets do GitHub, ou config_local.json no PC):
    META_ADS_TOKEN, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, CONFIG_MARKETING
    DRY_RUN=1 imprime a mensagem em vez de enviar.

Formato do CONFIG_MARKETING:
    {"conta": "<id da conta>", "chat_id": "<grupo de destino>",
     "campanhas": [{"id": "...", "apelido": "...", "lancamento": "dd/mm/aaaa",
                    "triagem": "offsite_conversion.custom.<id>",
                    "teto_lead_real": [minimo, meta] ou null}]}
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
        os.environ.setdefault(_k, _v if isinstance(_v, str) else json.dumps(_v))

META_TOKEN = os.environ["META_ADS_TOKEN"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CONFIG = json.loads(os.environ["CONFIG_MARKETING"])
CONTA = str(CONFIG["conta"])              # so esta conta; campanha de outra conta e recusada
CAMPANHAS = CONFIG["campanhas"]
# Destino: o grupo de marketing do CONFIG; sem ele, o chat padrao da secretaria.
TELEGRAM_CHAT_ID = str(CONFIG.get("chat_id") or os.environ["TELEGRAM_CHAT_ID"])
DRY_RUN = os.environ.get("DRY_RUN", "") in ("1", "true", "True")

GRAPH = "https://graph.facebook.com/v23.0"   # conferir a versao se o Meta devolver erro de versao
FUSO = dt.timezone(dt.timedelta(hours=-3))  # Brasilia; sem horario de verao desde 2019

# Lead: o mesmo "Leads" que o gerenciador mostra (evento Lead atribuido aos anuncios
# da campanha). Vale o primeiro nome que existir, para nao contar duas vezes.
LEAD_PADRAO = ("lead", "offsite_conversion.fb_pixel_lead")
for _c in CAMPANHAS:
    _c.setdefault("lead", LEAD_PADRAO)
    _c.setdefault("teto_lead_real", None)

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


def boletim(camp, agora, sob_demanda=False):
    cid = camp["id"]
    info = graph(cid, fields="effective_status,account_id")
    if str(info.get("account_id")) != CONTA:
        raise RuntimeError("campanha fora da conta configurada; nada foi lido")
    bruto = info.get("effective_status", "?")
    status = {"ACTIVE": "ativa", "PAUSED": "pausada", "CAMPAIGN_PAUSED": "pausada",
              "WITH_ISSUES": "com problema", "IN_PROCESS": "em processamento"}.get(bruto, bruto)
    campos = "spend,impressions,actions"

    acumulado = graph(f"{cid}/insights", fields=campos, date_preset="maximum").get("data", [])
    hoje = graph(f"{cid}/insights", fields=campos, date_preset="today").get("data", [])

    # Últimas 6 horas: breakdown por hora no fuso da conta, de ontem até hoje.
    # time_increment=1 é obrigatório: sem ele o Meta SOMA a mesma hora dos dois dias numa
    # linha só, com a data de ontem, e a janela de hoje saía sempre zerada (erro de 21/09/2026).
    ontem = (agora - dt.timedelta(days=1)).date().isoformat()
    por_hora = graph(f"{cid}/insights", fields=campos,
                     breakdowns="hourly_stats_aggregated_by_advertiser_time_zone",
                     time_range=json.dumps({"since": ontem, "until": agora.date().isoformat()}),
                     time_increment=1, limit=100).get("data", [])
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

    quando = f"{agora:%d/%m %Hh%M} (pedido)" if sob_demanda else f"{agora:%d/%m %Hh}"
    partes = [f"📊 <b>{html.escape(camp['apelido'])}</b> · {quando}",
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


def enviar_boletins(sob_demanda=False):
    """Manda um boletim por campanha. Sob demanda: hora com minutos e sempre com som."""
    agora = dt.datetime.now(FUSO)
    if not sob_demanda:
        agora = agora.replace(minute=0, second=0, microsecond=0)
    silencioso = (not sob_demanda) and agora.hour < 7  # madrugada chega sem som
    for camp in CAMPANHAS:
        try:
            texto = boletim(camp, agora, sob_demanda)
        except Exception as e:  # nunca deixa o erro mudo
            texto = f"⚠️ Boletim da campanha {html.escape(camp['apelido'])} falhou: {html.escape(str(e))}"
        enviar(texto, silencioso)


def main():
    enviar_boletins()


if __name__ == "__main__":
    main()
