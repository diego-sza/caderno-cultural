# Caderno Cultural

Agenda cultural pessoal de São Paulo. Fase 1: filmes autorais (estreias no Brasil e o que está no radar).

- **GitHub Actions** coleta todo dia de manhã, sem IA, e grava `data/caderno.json`.
- **Planilha Google + Apps Script** envia o e-mail a cada 14 dias (quarta, 20h) e grava os cliques dos botões.
- As regras de seleção ficam em `config.yaml` e podem ser editadas a qualquer momento.

---

## Instalação (uns 20 minutos)

### 1. Criar o repositório

1. Abra **github.com/new**.
2. Em *Repository name*, escreva `caderno-cultural`. Marque **Public** e clique em **Create repository**.
3. Na página seguinte, clique em **uploading an existing file**.
4. Descompacte o zip e arraste **tudo o que está dentro da pasta** `caderno-cultural` (inclusive a pasta `.github`) para a página.
5. Clique em **Commit changes**.

> O repositório é público porque o e-mail lê o arquivo `data/caderno.json` direto dele. Lá só ficam listas de filmes. Suas avaliações ficam na sua planilha, e o token do TMDB fica no cofre.

### 2. Guardar o token do TMDB no cofre

1. No repositório: **Settings → Secrets and variables → Actions → New repository secret**.
2. *Name*: `TMDB_TOKEN`. *Secret*: cole o **API Read Access Token** (o longo, que começa com `eyJ`).
3. **Add secret**.

### 3. Rodar a primeira coleta

1. Aba **Actions**. Se aparecer um aviso, clique para habilitar os workflows.
2. À esquerda, **Coletar**. À direita, **Run workflow → Run workflow**.
3. A primeira vez demora de 3 a 6 minutos, porque o script aprende quem são os autores a partir de filmes aclamados. Depois fica rápida.
4. Quando ficar verde, abra `data/caderno.json` no repositório para ver o resultado.

### 4. Criar a planilha e o script

1. Abra **sheets.new** e dê o nome `Caderno Cultural`.
2. Menu **Extensões → Apps Script**.
3. Apague o conteúdo do editor, cole o arquivo `apps-script/Code.gs` inteiro e salve (ícone de disquete).
4. No topo, escolha a função **setup** e clique em **Executar**.
   - O Google vai pedir autorização. Como o script é seu, aparece o aviso "o Google não verificou este app": clique em **Avançado → Acessar Caderno Cultural (não seguro)** e permita.
   - No **Registro de execução** aparece `Sua chave secreta (FEEDBACK_KEY): ...`. Guarde-a para o passo 6.
5. Clique em **Implantar → Nova implantação**. Na engrenagem, escolha **App da Web**.
   - *Executar como*: **Eu**.
   - *Quem pode acessar*: **Qualquer pessoa**. Os links só funcionam com a sua chave secreta.
   - **Implantar** e copie o endereço que termina em `/exec`.
6. No código, cole esse endereço em `APP_URL: ''` (linha 12, no bloco CONFIG) e salve.

### 5. Ligar a planilha ao GitHub

No GitHub, em **Settings → Secrets and variables → Actions**, crie mais dois segredos:

| Name | Secret |
|---|---|
| `FEEDBACK_URL` | o endereço `/exec` do passo 4.5 |
| `FEEDBACK_KEY` | a chave secreta do passo 4.4 |

### 6. Testar o e-mail

No editor do Apps Script, escolha a função **enviarCaderno** e clique em **Executar**. O e-mail chega em um ou dois minutos. Daí em diante, ele sai sozinho a cada 14 dias.

---

## Uso diário

- **Imperdível / Curioso / Não é pra mim:** um clique grava. Vale a última resposta.
- **Já conheço:** abre a avaliação (Excelente, Bom, Ok, Não gostei). *Excelente* passa a seguir o diretor.
- Depois de avaliar, a página oferece **Seguir** ou **Silenciar** quem dirigiu.
- Na coleta seguinte, suas respostas mudam os pesos. Cerca de um quarto das vagas fica reservado a descobertas fora do seu perfil.

## Ajustes

- **Regras e pesos:** `config.yaml`, editável pelo próprio GitHub (ícone de lápis).
- **Destinatários, dia e hora do e-mail:** bloco `CONFIG` no início do `Code.gs`. Depois de mudar, rode `setup` de novo.
- **Ver as avaliações:** abas `avaliacoes` e `pessoas` da planilha.

## Próximas fases

2. Salas de cinema: Cinemateca, IMS, CineSesc, CCSP, Cinusp, Belas Artes, Ingresso.com (a seção *Última chance* começa a ser preenchida).
3. Teatro e exposições.
4. Widget no celular e lembretes no TickTick.
5. Revisão mensal dos pesos com o Claude.
