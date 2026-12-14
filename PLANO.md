# Bot Telegram + Boletins 4x/dia (Fase 2)

## O que ele faz
Um programa (Python) roda de graça na nuvem (GitHub Actions), nos horários
combinados. Em cada rodada ele:
1. Lê os e-mails novos das duas contas dentro da janela daquele bloco.
2. Classifica com as regras de `../regras-de-triagem.md`.
3. Aplica etiqueta no Gmail (🔴 / 🟡 / ⚪) e marca ruído como lido.
4. Envia um boletim no meu Telegram com o que é 🔴 e 🟡.

## Horários dos boletins (fuso Brasil, BRT = UTC-3)
| Boletim | Cobre o período | Cron em UTC (GitHub) |
|---|---|---|
| 09:00 | 18:00 (véspera) → 09:00 | `0 12 * * *` |
| 12:00 | 09:00 → 12:00 | `0 15 * * *` |
| 15:00 | 12:00 → 15:00 | `0 18 * * *` |
| 18:00 | 15:00 → 18:00 | `0 21 * * *` |

## O que eu (Igor) preciso providenciar (setup único)
1. **Bot do Telegram:**
   - No Telegram, falar com o `@BotFather`, mandar `/newbot`, escolher nome.
   - Ele devolve um TOKEN (guardar).
   - Falar com o `@userinfobot` para pegar meu CHAT ID (número da minha conta).
2. **Acesso do Gmail com escrita (API do Google):**
   - Em console.cloud.google.com, criar um projeto, ativar a "Gmail API".
   - Criar credencial OAuth (tipo "App para computador").
   - Rodar uma vez o script `pegar_token.py` no meu PC para gerar o
     refresh_token (autorizo na tela do Google, uma vez só).
3. **GitHub:**
   - Criar um repositório privado e subir esta pasta.
   - Em Settings > Secrets and variables > Actions, cadastrar os segredos:
     `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`,
     `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`.
   - O arquivo `boletim.yml` vai para `.github/workflows/` e agenda tudo.

## Arquivos desta pasta
- `triagem.py` — o cérebro: lê, classifica, etiqueta, envia.
- `pegar_token.py` — rodar UMA vez no PC para gerar o refresh_token do Gmail.
- `requirements.txt` — bibliotecas necessárias.
- `boletim.yml` — o agendador (vai para `.github/workflows/boletim.yml`).

## Custo
Zero. GitHub Actions dá 2000 minutos/mês grátis em repositório privado; 4
rodadas curtas por dia usam uma fração disso. Sem token do Claude por rodada
(a classificação é por regras; se um dia eu quiser classificação por IA, dá para
plugar a API do Claude, mas começa sem).

## Segurança
- As chaves ficam só nos Secrets do GitHub (nunca no código).
- O bot só ENVIA boletim. Nunca responde e-mail em meu nome.
- Ruído vira lido; aviso de suspensão/segurança de conta NUNCA é marcado lido.


## Robô do Procon (14/12/2026; construído, ainda desligado)
Notificação do Procon que chega por e-mail vira caso no FaceJud (Ouvidoria,
bloco Procon). Arquivo `procon.py`, chamado só na varredura de hora
em hora (`MODO=prazos`), para nunca rodar junto com o boletim (o `prazos.yml`
tem `concurrency`, uma rodada por vez).

- Busca no Gmail pelo Secret `PROCON_BUSCA` (exemplo de formato:
  `to:<caixa> from:<remetente> has:attachment newer_than:10d`). Pula o que já tem
  a etiqueta 🏛️ Procon no FaceJud, as respostas (assunto com Re:/RES:) e quem não
  está no `from:` da busca. Baixa os anexos PDF ou imagem (até 20 MB por e-mail,
  15 e-mails por rodada) e manda ao FaceJud (`FACEJUD_PROCON_URL`, chave
  `FACEJUD_PROCON_TOKEN`). Quem lê o PDF com a IA e decide é o FaceJud.
- Resposta criado, já existia, repetido, sem cliente, manual ou ignorado: põe a
  etiqueta. Erro ou 503: sem etiqueta, tenta na hora seguinte.
- Aviso no Telegram (mesmo canal do boletim), uma linha por e-mail: caso criado,
  já existia, sem cliente ou "cadastrar à mão".
- Faltando um dos três Secrets, a etapa é pulada (uma linha de log). O log do
  Actions só mostra contagem, nunca nome, assunto ou remetente (repo público).
- Teste no PC, sem mexer em nada: `set DRY_RUN=1`, `set PROCON_BUSCA=...` e
  `python procon.py` (só mostra o que iria ao FaceJud; não chama, não etiqueta,
  não manda Telegram).
- Manual do lado do FaceJud: `painel-notas/ouvidoria-LEIA-ME.md`, seção Robô do Procon.

---

**Navegação:** [Contexto da repartição](../CLAUDE.md) · [Painel Geral](../../PAINEL-GERAL.md) · [Mapa do Cérebro](../../MAPA-DO-CEREBRO.md)
