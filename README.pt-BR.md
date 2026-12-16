# PerpBTCLighter

🌐 [English](README.md) · **Português** · [Español](README.es.md)

Bot em Python para o **perpétuo de BTC na Lighter** (liquidação em USDC). Roda esta estratégia: a tendência EMA escolhe o lado e a onda UT Bot 30m escolhe o timing, então a posição só é mantida enquanto os dois concordam — repiques contra a tendência saem para flat e reentram quando a onda realinha. Uma EMA oposta confirmada em candles fechados de 15 min fecha a posição e só então abre o lado oposto.

A diferença é a execução. A Lighter não cobra **gas nem taxas de negociação**, então o stop pode ser reajustado à vontade: depois do stop inicial de 1%, o bot move para **breakeven em +1%** e depois faz **trailing de 0,5% atrás do melhor preço**, modificando a ordem nativa de stop no lugar sempre que o ratchet melhora. Sem LLM, sem navegador.

> O modo live coloca ordens reais e pode perder a margem. Um stop nativo não garante o preço de execução nem evita toda liquidação. Comece pela verificação somente leitura; ela não é um backtest.

## Como funciona

1. **Sinal:** o bot lê 1500 candles fechados de 15 min de BTCUSDT na Aster. A tendência usa os últimos 500: conversão Heikin-Ashi e bandas EMA de 21 períodos sobre máximas e mínimas, com filtro de inclinação, confirmadas por 2 candles fechados consecutivos. Uma confirmação de tendência de alta em 1h ajuda a filtrar a virada de viés baixista para altista; um sinal de reversão recente na direção oposta pode adiar a entrada. O timing vem do UT Bot 2026 em candles de 30m agregados do mesmo histórico (motor duplo: compra Key 2 / ATR 300, venda Key 2 / ATR 1). O estado desejado é o lado da EMA somente enquanto o UT concorda, e flat caso contrário (`--no-ut-timing` mantém só a tendência EMA).
2. **Execução:** entradas são ordens market IOC com preço limite de pior execução 0,5% além do mark, dimensionadas pela regra de margem abaixo, depois de definir **alavancagem isolada** (padrão 10x) no mercado BTC. O preenchimento é confirmado consultando a posição; um IOC sem fill deixa o bot flat. Depois de uma saída por stop (ou fechamento manual) o mesmo lado fica bloqueado até o estado desejado passar por flat (ou o lado da EMA mudar, após fechamento manual); uma saída em repique pode reentrar no mesmo lado assim que o UT realinhar. O primeiro ciclo após iniciar só observa (e pré-define a alavancagem isolada); depois o loop roda a cada 5 segundos, atualizando o sinal só quando um novo candle de 15 min fecha (cache entre fechamentos, HTTP keep-alive, backoff em erros), enquanto o trailing do stop é checado a cada loop contra o mark. Posição + saldo livre vêm de uma única chamada de conta por loop; o mark usa o endpoint de mercado único; a existência do stop nativo é reconferida a cada ~30s (se sumir, recoloca ou fecha a posição).
3. **Proteção:** um stop-loss nativo reduce-only é colocado imediatamente após a entrada, a 1% do preço de entrada (`--stop-bps 100`). **Se o stop não puder ser colocado, a posição é fechada na hora** — o bot nunca mantém posição sem proteção. Se o stop registrado sumir das ordens abertas, o bot recoloca uma vez e fecha a posição se falhar. Com o trade 1% no lucro (`--breakeven-bps 100`; `0` desativa), o stop vai para o preço de entrada e depois faz trailing de 0,5% atrás do melhor preço observado (`--trail-bps 50`; `0` mantém só o breakeven), apenas apertando — nunca afrouxa — e modificando só quando a melhora é de pelo menos 0,05% do preço, para evitar spam de API. Uma modificação que falha mantém o stop anterior e tenta de novo no próximo loop. Mantenha o estado privado entre reinícios, rode uma única instância por conta e não opere o mesmo mercado BTC manualmente com o bot ligado.
4. **Relatório + controles manuais + MCP:** uma página diária (EN/PT/ES) com botões manuais de Abrir/Fechar, Pausar/Retomar e Parar atrás de uma senha de controle, mais um servidor MCP para um assistente de IA consultar o bot e (com senha) enviar os mesmos comandos manuais via HTTPS. Veja abaixo.

### Por que breakeven + trailing aqui

Base de backtest (125 dias de BTC 15m, EMA confirmação 2 + timing UT, retorno sobre o nocional): só stop inicial de 1% **+37,0%** (drawdown −6,8%); só breakeven **+23,1%**; breakeven + trailing de 0,5% **+39,6%** (drawdown −5,6%). Em venues onde cada movimento de stop custa gas, só breakeven é o compromisso usual. Na Lighter os movimentos são grátis, então o trailing compensa. Performance passada não é garantia.

| Arquivo | Responsabilidade |
|---|---|
| `lighter_signals.py` | Regras de entrada e filtros de tendência/reversão |
| `lighter_client.py` | Wrapper SDK/REST da Lighter: mercado, conta, ordens, stops |
| `lighter_bot.py` | Coordenação, máquina de estados, sizing, gestão de stop/trailing |
| `lighter_report.py` | Relatório em texto no horário de São Paulo |
| `lighter_daily.py` / `report_web/` | Dados diários e página (EN, PT, ES) |
| `report_refresh.py` | Endpoint local atrás dos botões "Atualizar agora" e manuais |
| `mcp_server.py` | Servidor MCP (streamable HTTP, loopback) para o Muse |

## Instalar e verificar sem risco de ordem

Requer Python 3.10+.

```bash
git clone https://github.com/<owner>/PerpBTCLighter.git
cd PerpBTCLighter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

umask 077
mkdir -p state
export STATE_DIRECTORY="$PWD/state"
python lighter_bot.py --check
```

`--check` é somente leitura: busca o sinal e o mercado BTC ao vivo (índice de mercado 1, 5 casas de tamanho, 1 casa de preço, mínimo de 0,00007 BTC e 10 USDC no momento da escrita) e, quando há credenciais, a posição e o USDC livre da conta. Sem credenciais usa só dados públicos e não envia ordens.

## Configurar a chave de API da Lighter para o modo live

1. Deposite USDC na Lighter e crie uma **chave de API** em [app.lighter.xyz/apikeys](https://app.lighter.xyz/apikeys). Use um índice entre **4 e 254** (0–3 são reservados aos apps web/mobile). Guarde a chave privada da API quando ela for mostrada — ela aparece uma única vez.
2. Encontre seu **índice de conta** (mostrado na mesma página de chaves de API / detalhes da conta).
3. Provisione três arquivos de credencial, modo `600`, numa pasta que só o usuário do bot lê (`700`), fora do checkout — em produção prefira credenciais do systemd (`LoadCredential=`), que o bot lê de `$CREDENTIALS_DIRECTORY`:
   - `account-index` — ex.: `12345`
   - `api-key-index` — ex.: `4`
   - `api-private-key` — a chave privada da API, uma linha

```bash
export CREDENTIALS_DIRECTORY='/caminho/privado/credenciais'
python lighter_bot.py --check   # agora também lê posição + USDC livre
python lighter_bot.py --live    # padrões: margem 50/60%, 10x isolada, stop 1%, breakeven 1%, trail 0,5%
```

Quem tiver a chave privada da API pode operar a conta (ela sozinha não saca para endereço externo, mas trate como senha). Nunca envie para GitHub, chat ou logs. As flags `--account-index` / `--api-key-index` sobrescrevem os arquivos de índice; a chave só é lida do arquivo dela.

> **Aviso de conta compartilhada:** se a mesma conta Lighter também roda outras posições ou bots, o saldo livre de USDC e a margem são compartilhados. O sizing usa **só o USDC livre**, então a margem de outra posição reduz as entradas deste bot — e vice-versa. Uma subconta dedicada evita surpresas.

### Margem

Cada **nova** entrada usa **60% do USDC livre** no momento da entrada (`--margin-pct 60`), arredondado para baixo nos centavos, mas nunca menos que **50 USDC** (`--margin-usdt 50`): com 50 USDC livres a margem é 50; com 83,33 USDC, 50; com 100 USDC, 60; com 200 USDC, 120. Posições existentes não são redimensionadas. A 10x padrão o nocional mínimo é US$ 500, bem acima do mínimo de 10 USDC da Lighter, e sem taxas as saídas em repique do timing UT custam só spread/slippage.

Nota de risco: margem de 60% a 10x significa que o stop de 1% é 10% da margem, ou seja cerca de **6% da carteira por trade stopado**, e stops consecutivos compõem sobre um saldo menor. Os outros 40% ficam livres. Abaixo de ~84 USDC livres o piso de 50 USDC é mais que 60% (margem 50 com 60 livres: um stop custa ~8,3% da carteira), e o bot não abre se o saldo livre não bancar a margem — mantenha pelo menos **~84 USDC livres** para a regra dos 60% governar.

## Página diária e controles manuais

`lighter_daily.py` escreve `summary.json` + `day/AAAA-MM-DD.json` para a página estática em `report_web/` (dias de São Paulo, sinais recalculados com a regra do bot, trades e PnL estimado — taxas na Lighter são zero; o PnL de fechamento é estimado pelo mark na detecção do fechamento, pois os preços de fill não são relidos):

```bash
python lighter_daily.py --status "$STATE_DIRECTORY/lighter-status.json" \
    --state "$STATE_DIRECTORY/lighter-state.json" \
    --archive /opt/btclighter/report-archive --out /opt/btclighter/report
```

Os botões **Atualizar agora** e **Trading manual** (Abrir na direção atual da EMA estando flat, Fechar posição, Pausar/Retomar entradas, Parar) passam pelo `report_refresh.py` na porta loopback **8792** (só loopback; o nginx faz proxy). Os comandos precisam da senha de controle no header `X-Control-Key`; o endpoint confere em tempo constante e escreve um arquivo de comando que o bot consome no próximo loop. Uma abertura manual usa a regra normal de margem e stop, e segura durante repiques do UT (virada de EMA e breakeven/trailing continuam valendo). Após um fechamento manual o bot não reverte; espera a próxima virada da EMA. **Pausar** para novas entradas enquanto a gestão de posição e stop continua; **Parar** fecha qualquer posição aberta E pausa entradas até Retomar (um Abrir manual sobrescreve pausa/parada como ação humana explícita). Ambos persistem entre reinícios e aparecem no status/relatório (`paused` + `last_manual`). Limites de segurança: 5 senhas erradas travam os botões por 15 minutos, um comando a cada 15 segundos, comandos com mais de 2 minutos são ignorados e cada um roda uma vez, requisições de outro site são recusadas, o navegador nunca guarda a senha.

**Arquivo da senha de controle:** crie `/etc/btclighter/control-key` (modo 600, pelo menos 16 caracteres). Se você roda outro bot com o mesmo mecanismo de control-key, pode apontar `--control-key-file` para esse arquivo existente e uma senha controla os dois:

```ini
# /etc/systemd/system/btclighter-refresh.service  (seção [Service])
LoadCredential=control-key:/etc/btclighter/control-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/report_refresh.py --port 8792 \
  --request-file /run/btclighter-refresh/request \
  --control-file /run/btclighter-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Adicione `--manual-command-file /run/btclighter-refresh/control.json` ao `ExecStart` do bot. No nginx, sirva o relatório num caminho secreto próprio e faça proxy dos dois endpoints POST, por exemplo:

```nginx
location = /btc-report/<token>/refresh {
    limit_except POST { deny all; }
    proxy_pass http://127.0.0.1:8792/refresh;
    proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
}
location = /btc-report/<token>/control {
    limit_except POST { deny all; }
    proxy_pass http://127.0.0.1:8792/control;
    proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
}
```

## Servidor MCP (consultar e operar a partir de um assistente de IA)

`mcp_server.py` é um servidor MCP (Model Context Protocol) streamable-HTTP mínimo, só stdlib, para um assistente de IA (por exemplo o Muse) operar o bot conversando: pergunte "como está o bot?" e receba o status ao vivo, ou diga "para" / "abre" e o comando é enviado — protegido por senha, veja abaixo.

**Arquitetura e segurança.** O servidor escuta em **127.0.0.1:8793** (só loopback) e é exposto apenas via nginx com HTTPS. Ele **não guarda credenciais da Lighter e não assina nada**: as ferramentas de leitura servem os arquivos de status/estado/relatório do bot, e as de escrita só gravam o mesmo arquivo de comando `control.json` que os botões do relatório usam. O bot consome no próximo loop e aplica as próprias checagens (abertura só flat, lado da EMA obrigatório, regra de margem, stop nativo) antes de qualquer trade. Tokens e senhas nunca são logados. A inicialização falha fechada: arquivo de token/senha ausente ou curto demais aborta o processo.

**Ferramentas.**

| Ferramenta | Auth | Semântica |
|---|---|---|
| `bot_status` | token | Fase, preço, sinal trend/UT/desired, posição aberta e stop (trigger, fase, melhor preço), bloqueio de entrada, flag pausado, último comando manual, USDC livre, próxima margem, alavancagem, última abertura/fechamento |
| `recent_trades` | token | Entradas mais recentes do histórico de aberturas/fechamentos, mais novas primeiro (`limit`, padrão 20, máx. 100) |
| `signal_now` | token | Trend / UT / desired / preço mais recentes do arquivo de status (sem buscar rede) |
| `report_summary` | token | Resumo do relatório diário de hoje, ou `{available: false}` |
| `manual_open` | token + senha | Abre no próximo loop na direção atual da EMA, margem max(50 USDC, 60% do USDC livre) a 10x isolada com stop nativo; segura em repiques do UT; sobrescreve pausa/parada como ação humana explícita |
| `manual_close` | token + senha | Fecha a posição aberta; o bot **continua operando** depois (vale o bloqueio de reentrada pós-fechamento manual) |
| `pause_bot` | token + senha | Bloqueia novas entradas até retomar; posição aberta é mantida e totalmente gerenciada |
| `stop_bot` | token + senha | Fecha qualquer posição aberta **e** pausa novas entradas até `resume_bot` — a parada completa |
| `resume_bot` | token + senha | Limpa pausa/parada; entradas automáticas voltam no próximo sinal |

**Dois segredos, dois papéis.** O **token bearer** (`--mcp-token-file`, pelo menos 32 caracteres) é acesso só de leitura: quem o tem vê status, sinal e histórico, nada além. A **senha de controle** (`--control-key-file`, o mesmo arquivo dos botões do relatório) protege cada ferramenta de escrita além do token. Cinco senhas erradas travam as escritas por 15 minutos (nem a correta passa durante o lock) e no máximo um comando de escrita é aceito a cada 15 segundos. Ambos os segredos são comparados em tempo constante. Se você roda outro bot com o mesmo mecanismo de control-key, aponte `--control-key-file` para esse arquivo existente e compartilhe uma senha.

**Setup.** Gere o token uma vez no servidor e guarde num gerenciador de senhas:

```bash
umask 077
mkdir -p /etc/btclighter
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/btclighter/mcp-token
# senha de controle: pelo menos 16 caracteres, modo 600 (pule se reutilizar um control-key existente)
python3 -c "import secrets; print(secrets.token_urlsafe(18))" > /etc/btclighter/control-key
```

```ini
# /etc/systemd/system/btclighter-mcp.service
[Unit]
Description=PerpBTCLighter MCP server
After=network.target

[Service]
User=btclighter
LoadCredential=mcp-token:/etc/btclighter/mcp-token
LoadCredential=control-key:/etc/btclighter/control-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/mcp_server.py --port 8793 \
  --status-file /opt/btclighter/state/lighter-status.json \
  --state-file /opt/btclighter/state/lighter-state.json \
  --control-file /run/btclighter-refresh/control.json \
  --archive-dir /opt/btclighter/report-archive \
  --mcp-token-file ${CREDENTIALS_DIRECTORY}/mcp-token \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Exponha só via nginx com TLS — o endpoint público precisa ser HTTPS, nunca HTTP puro, pois o token bearer viaja num header. Rate limiting no nginx (`limit_req`) nessa location é recomendado:

```nginx
limit_req_zone $binary_remote_addr zone=btcmcp:10m rate=30r/m;
location /btc-mcp/ {
    limit_req zone=btcmcp burst=10 nodelay;
    proxy_pass http://127.0.0.1:8793/mcp;
    proxy_http_version 1.1;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Content-Type $content_type;
}
```

**Conectando um cliente.** No setup de conectores do seu cliente MCP, adicione um servidor MCP remoto com URL `https://<seu-servidor>/btc-mcp/` e o token bearer como credencial de Authorization. Digite o token só ali — nunca em chat, neste repo ou em arquivo commitado. O assistente então lê o status só com o token; para abrir/fechar/pausar/parar/retomar ele também precisa fornecer a senha de controle por comando, então mantenha essa senha fora da config do conector e forneça só quando quiser uma ação de verdade.

**Rotação.** Troque o arquivo do token e `systemctl restart btclighter-mcp` para rotacionar a leitura; troque o control-key e reinicie `btclighter-mcp` e `btclighter-refresh` para rotacionar a senha. Valores antigos param de funcionar imediatamente no restart.

## Notas de deploy (systemd)

Layout sugerido no servidor: pasta de instalação `/opt/btclighter`, serviços `btclighter` (bot), `btclighter-refresh` (endpoint do relatório), `btclighter-mcp`, mais um timer rodando `lighter_daily.py` + `lighter_report.py` a cada 30 minutos.

```ini
# /etc/systemd/system/btclighter.service
[Unit]
Description=PerpBTCLighter BTC bot on Lighter
After=network-online.target

[Service]
User=btclighter
StateDirectory=btclighter
LoadCredential=account-index:/etc/btclighter/account-index
LoadCredential=api-key-index:/etc/btclighter/api-key-index
LoadCredential=api-private-key:/etc/btclighter/api-private-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/lighter_bot.py --live \
  --manual-command-file /run/btclighter-refresh/control.json
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Os padrões já codificam margem 50/60%, 10x isolada, stop 1%, breakeven 1%, trail 0,5%, timing UT ligado — só adicione flags para mudar. Faça deploy flat se possível (uma posição aberta sob outras regras sai em repique no primeiro ciclo se o UT discordar), mantenha sempre a pasta de estado e rode uma única instância. Antes do primeiro live, confira com `--check` se índice de conta, USDC livre e sinal estão certos, e acompanhe a primeira entrada/colocação de stop no journal: colocação de ordens, semântica de modificação do stop e confirmação de fill só são totalmente verificáveis com credenciais reais.
