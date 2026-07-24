"""
Rode este arquivo UMA VEZ no seu PC para gerar o refresh_token do Gmail.

Passos:
1. No console.cloud.google.com, ative a "Gmail API" e crie uma credencial
   OAuth do tipo "App para computador". Baixe o JSON e salve como
   `credenciais.json` nesta mesma pasta.
2. No terminal, dentro desta pasta:
       pip install -r requirements.txt
       python pegar_token.py
3. Vai abrir o navegador. Faça login com a conta do Gmail e autorize.
4. O script imprime o CLIENT_ID, CLIENT_SECRET e REFRESH_TOKEN.
   Guarde os tres: eles viram Secrets no GitHub.
"""

from google_auth_oauthlib.flow import InstalledAppFlow

# Escopo de MODIFICACAO: permite ler, etiquetar e marcar como lido.
ESCOPOS = ["https://www.googleapis.com/auth/gmail.modify"]

def main():
    flow = InstalledAppFlow.from_client_secrets_file("credenciais.json", ESCOPOS)
    cred = flow.run_local_server(port=0)
    print("\n=== GUARDE ESTES VALORES (viram Secrets no GitHub) ===")
    print("GMAIL_CLIENT_ID     =", cred.client_id)
    print("GMAIL_CLIENT_SECRET =", cred.client_secret)
    print("GMAIL_REFRESH_TOKEN =", cred.refresh_token)

if __name__ == "__main__":
    main()
