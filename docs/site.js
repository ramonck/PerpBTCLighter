'use strict';
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ---------- i18n ---------- */
const I18N = {
en:{'skip':'Skip to content','nav.github':'View on GitHub','hero.eyebrow':'Open source · Python · Lighter · No gas, no trading fees','hero.title.a':'BTC trend-following with a stop that ','hero.title.b':'trails for free.','hero.lede':'The EMA trend picks the side, the UT Bot 30m wave picks the timing. Every entry carries a native stop that moves to breakeven at +1% and then trails 0.5% behind the best price — readjusted in place, because on Lighter stop moves cost nothing.','hero.cta':'Get the code','hero.cta2':'Try the stop playground','stat.tests':'offline tests','stat.trail':'trailing stop','stat.lev':'isolated leverage','stat.candles':'signal candles','legend.long':'Long','legend.short':'Short','legend.flat':'Flat (bounce)','legend.stop':'Trailing stop','legend.note':'Illustration — simulated price path, not market data.',
'how.title':'How it works','how.sub':'Two signals must agree before money moves. Everything else is protection.','how.1.t':'Read the trend','how.1.d':'1500 closed 15-min BTC candles from Aster; Heikin-Ashi EMA21 high/low bands with a slope filter, confirmed by 2 consecutive closed candles, a 1h gate on short-to-long flips, and a reversal-deferral filter.','how.2.t':'Time it with UT Bot','how.2.d':'The UT Bot 2026 wave on 30m candles decides timing: a position is held only while it agrees with the EMA side. Countertrend bounces exit to flat and re-enter when the wave realigns.','how.3.t':'Enter protected','how.3.d':"IOC market entry with a 0.5% worst-price bound, sized max(50 USDC, 60% of free balance) at 10x isolated. A native reduce-only stop is placed immediately — if it can't be, the position closes itself.",'how.4.t':'Let the stop evolve','how.4.d':'Initial stop 1% from entry. At +1% it jumps to breakeven, then trails 0.5% behind the best price, ratcheting only — modified in place whenever it improves, checked every 5-second loop.',
'ph.title':'One trade, six phases','ph.sub':'Scroll — the chart follows the lifecycle of a position.','ph.1.t':'Trend read','ph.1.d':'Closed 15m candles build Heikin-Ashi EMA21 bands. Price above the rising upper band for 2 closes: bias long. Below the falling lower band: bias short.','ph.2.t':'UT timing','ph.2.d':'The UT Bot 30m wave must agree. A bounce against the trend flips the desired state to flat — the bot steps aside instead of fighting the wave.','ph.3.t':'Protected entry','ph.3.d':'EMA and UT align: IOC market entry at max(50 USDC, 60% of free), 10x isolated, native reduce-only stop 1% away placed immediately — or the position closes itself.','ph.4.t':'Breakeven lock','ph.4.d':'At +1% in profit the stop jumps to the entry price. From here the trade can no longer lose (spread and slippage aside).','ph.5.t':'Trailing ratchet','ph.5.d':'The stop now trails 0.5% behind the best price, modified in place whenever it improves — free on Lighter, checked every 5 seconds, never loosening.','ph.6.t':'Exit & reset','ph.6.d':'Signal flips, bounce exit, or the trailing stop catches a reversal. After a stop-out the same side stays blocked until the signal resets through flat.',
'pg.title':'Stop playground','pg.sub':'Drag the sliders and watch the rule re-run over a synthetic price path. This is an illustration of the mechanics — the documented 125-day backtest is below.','pg.p1':'Stop only','pg.p2':'Breakeven only','pg.p3':'Breakeven + trail 0.5%','pg.stop':'Initial stop','pg.be':'Breakeven trigger','pg.trail':'Trail distance','pg.ret':'Return (notional)','pg.dd':'Max drawdown','pg.trades':'Trades · win rate','pg.note':'Synthetic path, same EMA + UT desired-state rule, no fees or slippage. Drag breakeven on with trail at 0 and watch winners get shaken out; add the trail back and the equity curve smooths.','pg.off':'off',
'bt.title':'Why breakeven + trailing here','bt.sub':'Backtest over ~125 days of BTC 15m candles, EMA confirm-2 + UT timing, return on notional. A backtest is an illustration of the rule, not a promise of future results.','bt.1.k':'1% stop only','bt.1.d':'drawdown −6.8%','bt.2.k':'Breakeven only','bt.2.d':'shakes you out of winners','bt.3.k':'Breakeven + 0.5% trail','bt.3.d':'drawdown −5.6% · what the bot runs','bt.note':'On venues where each stop move costs gas, breakeven-only is the usual compromise. On Lighter moves are free, so trailing is worth it.',
'cmp.a':'Gas-chain bot','cmp.b':'PerpBTCLighter','cmp.1.k':'Moving the stop','cmp.1.a':'Pays gas every time','cmp.1.b':'Free — modify in place','cmp.2.k':'Stop strategy','cmp.2.a':'Breakeven compromise','cmp.2.b':'Breakeven + 0.5% trailing ratchet','cmp.3.k':'Trading fees','cmp.3.a':'Commission + keeper fees','cmp.3.b':'Zero fees, spread only','cmp.4.k':'Operating it','cmp.4.a':'SSH and log files','cmp.4.b':'Report buttons + MCP chat control',
'arch.title':'Architecture','arch.sub':'One bot process holds the keys. Everything else talks to files.',
'ops.title':'Report, manual controls, MCP','ops.sub':"Watch it, override it, or just ask your AI assistant how it's doing.",'chat.title':'Assistant · MCP connected','chat.1':'How is the BTC bot?','chat.2':'Short 0.021 BTC from 42,610. Stop trailed to 42,388 (breakeven locked, +0.52% best). EMA short, UT short, desired short. Free: 84.20 USDC.','chat.3':'Stop the BTC bot','chat.4':'password required — confirm to close + pause','chat.5':'Done. Position closed, entries paused until you say resume. Stop order cancelled, account flat.',
'ops.1.t':'Daily report','ops.1.d':'Trilingual (EN/PT/ES) page: signal recomputed, trades, estimated PnL, live stop state — trigger, phase, best price.','ops.2.t':'Password-gated buttons','ops.2.d':'Open, Close, Pause, Stop, Resume. Constant-time check, 5 wrong tries lock for 15 minutes, one command per 15 seconds.','ops.3.t':'MCP server','ops.3.d':'Read status, signal and trades with a read-only token; send manual commands only with the control password on top.','ops.4.t':'Keys stay put','ops.4.d':'Report and MCP processes hold no exchange credentials and sign nothing — they drop a command file; the bot applies its own checks.','ops.5.t':'Fail-closed','ops.5.d':'No stop, no position. A vanished stop is re-placed once or the position closes. After a stop-out, the side blocks until the signal resets.','ops.6.t':'Fast where it counts','ops.6.d':'Signal on candle close with keep-alive HTTP, trailing checked every 5s loop, position + balance in one call.',
'qs.title':'Quickstart','qs.sub':'Read-only check first — it places no orders. Full instructions are in the README.','qs.tab1':'Install & test','qs.tab2':'API key & check','qs.tab3':'systemd','qs.copy':'Copy','qs.copied':'Copied','qs.cta':'Full setup in the README',
'disc.title':'Know the risks','disc.body':'Experimental software that places real leveraged orders. A native stop does not guarantee the fill price and does not prevent every liquidation. At 60% margin and 10x, one stopped trade costs about 6% of the wallet, and consecutive stops compound. Backtest and playground figures are illustrations, not promises. This is not financial advice — run the read-only check, read the code, and only deploy money you can afford to lose.',
'foot.risk':'Trading perpetuals can lose your margin. Not financial advice.'},
pt:{'skip':'Pular para o conteúdo','nav.github':'Ver no GitHub','hero.eyebrow':'Código aberto · Python · Lighter · Sem gas, sem taxas','hero.title.a':'Tendência em BTC com stop que ','hero.title.b':'segue o preço de graça.','hero.lede':'A tendência EMA escolhe o lado, a onda UT Bot 30m escolhe o momento. Cada entrada carrega um stop nativo que vai para o breakeven em +1% e depois segue 0,5% atrás do melhor preço — reajustado no lugar, porque na Lighter mover o stop não custa nada.','hero.cta':'Pegar o código','hero.cta2':'Testar o playground do stop','stat.tests':'testes offline','stat.trail':'trailing stop','stat.lev':'alavancagem isolada','stat.candles':'candles do sinal','legend.long':'Long','legend.short':'Short','legend.flat':'Flat (repique)','legend.stop':'Trailing stop','legend.note':'Ilustração — caminho de preço simulado, não é dado de mercado.',
'how.title':'Como funciona','how.sub':'Dois sinais precisam concordar antes de o dinheiro se mover. O resto é proteção.','how.1.t':'Ler a tendência','how.1.d':'1500 candles fechados de 15 min do BTC na Aster; bandas EMA21 Heikin-Ashi de máxima/mínima com filtro de inclinação, confirmação de 2 candles fechados, trava de 1h na virada short→long e filtro de reversão.','how.2.t':'Timing com UT Bot','how.2.d':'A onda UT Bot 2026 em candles de 30m decide o momento: a posição só é mantida enquanto ela concorda com o lado da EMA. Repiques contra a tendência saem para flat e reentram quando a onda realinha.','how.3.t':'Entrar protegido','how.3.d':'Entrada a mercado IOC com limite de pior preço de 0,5%, margem max(50 USDC, 60% do saldo livre) a 10x isolada. Um stop nativo reduce-only é colocado na hora — se não der, a posição se fecha sozinha.','how.4.t':'Stop que evolui','how.4.d':'Stop inicial a 1% da entrada. Em +1% ele pula para o breakeven e depois segue 0,5% atrás do melhor preço, só apertando — modificado no lugar sempre que melhora, checado a cada loop de 5 segundos.',
'ph.title':'Um trade, seis fases','ph.sub':'Role a página — o gráfico acompanha o ciclo de vida da posição.','ph.1.t':'Leitura da tendência','ph.1.d':'Candles fechados de 15m formam as bandas EMA21 Heikin-Ashi. Preço acima da banda superior subindo por 2 fechamentos: viés long. Abaixo da inferior caindo: viés short.','ph.2.t':'Timing UT','ph.2.d':'A onda UT Bot 30m precisa concordar. Um repique contra a tendência leva o estado desejado a flat — o robô sai da frente em vez de brigar com a onda.','ph.3.t':'Entrada protegida','ph.3.d':'EMA e UT alinham: entrada IOC com max(50 USDC, 60% do livre), 10x isolada, stop nativo reduce-only a 1% colocado na hora — ou a posição se fecha.','ph.4.t':'Trava no breakeven','ph.4.d':'Com +1% de lucro o stop pula para o preço de entrada. Daqui em diante o trade não perde mais (fora spread e slippage).','ph.5.t':'Catraca trailing','ph.5.d':'O stop passa a seguir 0,5% atrás do melhor preço, modificado no lugar sempre que melhora — grátis na Lighter, checado a cada 5 segundos, nunca afrouxa.','ph.6.t':'Saída e reset','ph.6.d':'Virada de sinal, saída em repique ou o trailing stop captura a reversão. Após um stop, o mesmo lado fica bloqueado até o sinal resetar passando por flat.',
'pg.title':'Playground do stop','pg.sub':'Arraste os controles e veja a regra rodar de novo sobre um caminho de preço sintético. É uma ilustração da mecânica — o backtest documentado de 125 dias está abaixo.','pg.p1':'Só stop','pg.p2':'Só breakeven','pg.p3':'Breakeven + trail 0,5%','pg.stop':'Stop inicial','pg.be':'Gatilho do breakeven','pg.trail':'Distância do trail','pg.ret':'Retorno (nocional)','pg.dd':'Drawdown máx.','pg.trades':'Trades · acertos','pg.note':'Caminho sintético, mesma regra EMA + UT, sem taxas nem slippage. Ligue o breakeven com trail em 0 e veja os vencedores serem expulsos; volte o trail e a curva de capital suaviza.','pg.off':'off',
'bt.title':'Por que breakeven + trailing aqui','bt.sub':'Backtest de ~125 dias de candles BTC 15m, EMA confirmação-2 + timing UT, retorno sobre o nocional. Backtest ilustra a regra, não promete resultado futuro.','bt.1.k':'Só stop de 1%','bt.1.d':'drawdown −6,8%','bt.2.k':'Só breakeven','bt.2.d':'expulsa você dos vencedores','bt.3.k':'Breakeven + trail 0,5%','bt.3.d':'drawdown −5,6% · o que o robô roda','bt.note':'Em venues onde cada movimento do stop custa gas, só breakeven é o compromisso usual. Na Lighter mover é grátis, então o trailing compensa.',
'cmp.a':'Robô em chain com gas','cmp.b':'PerpBTCLighter','cmp.1.k':'Mover o stop','cmp.1.a':'Paga gas toda vez','cmp.1.b':'Grátis — modifica no lugar','cmp.2.k':'Estratégia de stop','cmp.2.a':'Compromisso do breakeven','cmp.2.b':'Breakeven + catraca trailing 0,5%','cmp.3.k':'Taxas de trade','cmp.3.a':'Comissão + keeper','cmp.3.b':'Zero taxas, só spread','cmp.4.k':'Operar o robô','cmp.4.a':'SSH e arquivos de log','cmp.4.b':'Botões no relatório + controle MCP por chat',
'arch.title':'Arquitetura','arch.sub':'Um processo do robô guarda as chaves. Todo o resto conversa por arquivos.',
'ops.title':'Relatório, controles manuais, MCP','ops.sub':'Acompanhe, intervenha, ou simplesmente pergunte ao seu assistente de IA como ele está.','chat.title':'Assistente · MCP conectado','chat.1':'Como está o robô de BTC?','chat.2':'Short 0,021 BTC desde 42.610. Stop seguindo em 42.388 (breakeven travado, melhor +0,52%). EMA short, UT short, desejado short. Livre: 84,20 USDC.','chat.3':'Para o robô de BTC','chat.4':'senha necessária — confirme para fechar + pausar','chat.5':'Pronto. Posição fechada, entradas pausadas até você dizer retomar. Stop cancelado, conta flat.',
'ops.1.t':'Relatório diário','ops.1.d':'Página trilíngue (EN/PT/ES): sinal recalculado, trades, PnL estimado e estado ao vivo do stop — gatilho, fase, melhor preço.','ops.2.t':'Botões com senha','ops.2.d':'Abrir, Fechar, Pausar, Parar e Retomar. Checagem em tempo constante, 5 senhas erradas travam por 15 minutos, um comando a cada 15 segundos.','ops.3.t':'Servidor MCP','ops.3.d':'Leia status, sinal e trades com token somente-leitura; envie comandos manuais só com a senha de controle por cima.','ops.4.t':'Chaves no lugar','ops.4.d':'Relatório e MCP não guardam credenciais da exchange nem assinam nada — eles deixam um arquivo de comando; o robô aplica as próprias checagens.','ops.5.t':'Falha fechada','ops.5.d':'Sem stop, sem posição. Stop que some é recolocado uma vez ou a posição fecha. Após um stop, o lado bloqueia até o sinal resetar.','ops.6.t':'Rápido onde importa','ops.6.d':'Sinal no fechamento do candle com HTTP keep-alive, trailing checado a cada loop de 5s, posição + saldo numa chamada só.',
'qs.title':'Começo rápido','qs.sub':'Primeiro a checagem somente-leitura — ela não coloca ordens. Instruções completas no README.','qs.tab1':'Instalar e testar','qs.tab2':'Chave API e checagem','qs.tab3':'systemd','qs.copy':'Copiar','qs.copied':'Copiado','qs.cta':'Setup completo no README',
'disc.title':'Conheça os riscos','disc.body':'Software experimental que coloca ordens reais alavancadas. Um stop nativo não garante o preço de execução nem evita toda liquidação. Com 60% de margem a 10x, um trade stopado custa cerca de 6% da carteira, e stops seguidos compõem. Números de backtest e playground são ilustrações, não promessas. Isto não é recomendação de investimento — rode a checagem somente-leitura, leia o código e só deposite o que pode perder.',
'foot.risk':'Operar perpétuos pode perder sua margem. Não é recomendação de investimento.'},
es:{'skip':'Saltar al contenido','nav.github':'Ver en GitHub','hero.eyebrow':'Código abierto · Python · Lighter · Sin gas, sin comisiones','hero.title.a':'Tendencia en BTC con un stop que ','hero.title.b':'sigue el precio gratis.','hero.lede':'La tendencia EMA elige el lado, la onda UT Bot 30m elige el momento. Cada entrada lleva un stop nativo que pasa a breakeven en +1% y luego sigue 0,5% detrás del mejor precio — reajustado en el lugar, porque en Lighter mover el stop no cuesta nada.','hero.cta':'Obtener el código','hero.cta2':'Probar el playground del stop','stat.tests':'tests offline','stat.trail':'trailing stop','stat.lev':'apalancamiento aislado','stat.candles':'velas de señal','legend.long':'Long','legend.short':'Short','legend.flat':'Flat (rebote)','legend.stop':'Trailing stop','legend.note':'Ilustración — trayectoria de precio simulada, no datos de mercado.',
'how.title':'Cómo funciona','how.sub':'Dos señales deben coincidir antes de que se mueva el dinero. El resto es protección.','how.1.t':'Leer la tendencia','how.1.d':'1500 velas cerradas de 15 min de BTC desde Aster; bandas EMA21 Heikin-Ashi de máximos/mínimos con filtro de pendiente, confirmación de 2 velas cerradas, puerta de 1h en el giro short→long y filtro de reversión.','how.2.t':'Timing con UT Bot','how.2.d':'La onda UT Bot 2026 en velas de 30m decide el momento: la posición se mantiene solo mientras coincide con el lado EMA. Los rebotes contra la tendencia salen a flat y reentran cuando la onda se realinea.','how.3.t':'Entrar protegido','how.3.d':'Entrada de mercado IOC con límite de peor precio del 0,5%, margen máx(50 USDC, 60% del saldo libre) a 10x aislado. Un stop nativo reduce-only se coloca al instante — si no se puede, la posición se cierra sola.','how.4.t':'Stop que evoluciona','how.4.d':'Stop inicial al 1% de la entrada. En +1% salta a breakeven y luego sigue 0,5% detrás del mejor precio, solo ajustando — modificado en el lugar cada vez que mejora, revisado en cada ciclo de 5 segundos.',
'ph.title':'Un trade, seis fases','ph.sub':'Desplázate — el gráfico sigue el ciclo de vida de una posición.','ph.1.t':'Lectura de tendencia','ph.1.d':'Las velas cerradas de 15m forman las bandas EMA21 Heikin-Ashi. Precio sobre la banda superior creciente por 2 cierres: sesgo long. Bajo la inferior decreciente: sesgo short.','ph.2.t':'Timing UT','ph.2.d':'La onda UT Bot 30m debe coincidir. Un rebote contra la tendencia lleva el estado deseado a flat — el bot se aparta en vez de luchar contra la onda.','ph.3.t':'Entrada protegida','ph.3.d':'EMA y UT se alinean: entrada IOC con máx(50 USDC, 60% del libre), 10x aislado, stop nativo reduce-only al 1% colocado al instante — o la posición se cierra.','ph.4.t':'Bloqueo en breakeven','ph.4.d':'Con +1% de ganancia el stop salta al precio de entrada. Desde aquí el trade ya no puede perder (salvo spread y slippage).','ph.5.t':'Trinquete trailing','ph.5.d':'El stop sigue 0,5% detrás del mejor precio, modificado en el lugar cada vez que mejora — gratis en Lighter, revisado cada 5 segundos, nunca afloja.','ph.6.t':'Salida y reset','ph.6.d':'Giro de señal, salida por rebote o el trailing stop captura la reversión. Tras un stop, el mismo lado queda bloqueado hasta que la señal se resetee pasando por flat.',
'pg.title':'Playground del stop','pg.sub':'Arrastra los controles y mira la regla correr de nuevo sobre una trayectoria sintética. Es una ilustración de la mecánica — el backtest documentado de 125 días está abajo.','pg.p1':'Solo stop','pg.p2':'Solo breakeven','pg.p3':'Breakeven + trail 0,5%','pg.stop':'Stop inicial','pg.be':'Disparo de breakeven','pg.trail':'Distancia del trail','pg.ret':'Retorno (nocional)','pg.dd':'Drawdown máx.','pg.trades':'Trades · aciertos','pg.note':'Trayectoria sintética, misma regla EMA + UT, sin comisiones ni slippage. Activa breakeven con trail en 0 y mira cómo expulsa a los ganadores; vuelve el trail y la curva se suaviza.','pg.off':'off',
'bt.title':'Por qué breakeven + trailing aquí','bt.sub':'Backtest de ~125 días de velas BTC 15m, EMA confirmación-2 + timing UT, retorno sobre el nocional. Un backtest ilustra la regla, no promete resultados futuros.','bt.1.k':'Solo stop del 1%','bt.1.d':'drawdown −6,8%','bt.2.k':'Solo breakeven','bt.2.d':'te expulsa de los ganadores','bt.3.k':'Breakeven + trail 0,5%','bt.3.d':'drawdown −5,6% · lo que corre el bot','bt.note':'En venues donde cada movimiento del stop cuesta gas, solo breakeven es el compromiso habitual. En Lighter mover es gratis, así que el trailing vale la pena.',
'cmp.a':'Bot en chain con gas','cmp.b':'PerpBTCLighter','cmp.1.k':'Mover el stop','cmp.1.a':'Paga gas cada vez','cmp.1.b':'Gratis — modifica en el lugar','cmp.2.k':'Estrategia de stop','cmp.2.a':'Compromiso del breakeven','cmp.2.b':'Breakeven + trinquete trailing 0,5%','cmp.3.k':'Comisiones','cmp.3.a':'Comisión + keeper','cmp.3.b':'Cero comisiones, solo spread','cmp.4.k':'Operarlo','cmp.4.a':'SSH y archivos de log','cmp.4.b':'Botones en el informe + control MCP por chat',
'arch.title':'Arquitectura','arch.sub':'Un proceso del bot guarda las claves. Todo lo demás habla por archivos.',
'ops.title':'Informe, controles manuales, MCP','ops.sub':'Obsérvalo, intervén, o simplemente pregunta a tu asistente de IA cómo va.','chat.title':'Asistente · MCP conectado','chat.1':'¿Cómo va el bot de BTC?','chat.2':'Short 0,021 BTC desde 42.610. Stop siguiendo en 42.388 (breakeven bloqueado, mejor +0,52%). EMA short, UT short, deseado short. Libre: 84,20 USDC.','chat.3':'Detén el bot de BTC','chat.4':'contraseña requerida — confirma para cerrar + pausar','chat.5':'Listo. Posición cerrada, entradas pausadas hasta que digas reanudar. Stop cancelado, cuenta flat.',
'ops.1.t':'Informe diario','ops.1.d':'Página trilingüe (EN/PT/ES): señal recalculada, trades, PnL estimado y estado en vivo del stop — disparo, fase, mejor precio.','ops.2.t':'Botones con contraseña','ops.2.d':'Abrir, Cerrar, Pausar, Detener y Reanudar. Verificación en tiempo constante, 5 errores bloquean 15 minutos, un comando cada 15 segundos.','ops.3.t':'Servidor MCP','ops.3.d':'Lee estado, señal y trades con un token de solo lectura; envía comandos manuales solo con la contraseña de control encima.','ops.4.t':'Claves en su sitio','ops.4.d':'Informe y MCP no guardan credenciales del exchange ni firman nada — dejan un archivo de comando; el bot aplica sus propias verificaciones.','ops.5.t':'Falla cerrado','ops.5.d':'Sin stop, sin posición. Un stop que desaparece se repone una vez o la posición se cierra. Tras un stop, el lado se bloquea hasta que la señal se resetee.','ops.6.t':'Rápido donde importa','ops.6.d':'Señal al cierre de vela con HTTP keep-alive, trailing revisado en cada ciclo de 5s, posición + saldo en una llamada.',
'qs.title':'Inicio rápido','qs.sub':'Primero la verificación de solo lectura — no coloca órdenes. Instrucciones completas en el README.','qs.tab1':'Instalar y probar','qs.tab2':'Clave API y verificación','qs.tab3':'systemd','qs.copy':'Copiar','qs.copied':'Copiado','qs.cta':'Setup completo en el README',
'disc.title':'Conoce los riesgos','disc.body':'Software experimental que coloca órdenes reales apalancadas. Un stop nativo no garantiza el precio de ejecución ni evita toda liquidación. Con 60% de margen a 10x, un trade detenido cuesta cerca del 6% de la cartera, y los stops seguidos se componen. Las cifras de backtest y playground son ilustraciones, no promesas. Esto no es asesoría financiera — corre la verificación de solo lectura, lee el código y deposita solo lo que puedas perder.',
'foot.risk':'Operar perpetuos puede perder tu margen. No es asesoría financiera.'}};
let LANG = localStorage.getItem('pbl-lang') || 'en';
function applyLang(lang){
  LANG = I18N[lang] ? lang : 'en';
  localStorage.setItem('pbl-lang', LANG);
  document.documentElement.lang = LANG === 'pt' ? 'pt-BR' : LANG;
  document.querySelectorAll('[data-i18n]').forEach(el => {
    const v = I18N[LANG][el.dataset.i18n];
    if (v != null) el.textContent = v;
  });
  document.querySelectorAll('.lang button').forEach(b =>
    b.setAttribute('aria-pressed', String(b.dataset.lang === LANG)));
}
document.querySelectorAll('.lang button').forEach(b =>
  b.addEventListener('click', () => applyLang(b.dataset.lang)));

/* ---------- synthetic market + strategy sim ---------- */
function mulberry32(a){return function(){a|=0;a=a+0x6D2B79F5|0;let t=Math.imul(a^a>>>15,1|a);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296;}}
const N = 260;
// [endFraction, driftPerPoint, desiredState]
const REGIMES = [
  [0.15,-0.0017,-1],[0.23, 0.0013, 0],[0.31,-0.0012,-1],[0.38, 0.0016, 0],
  [0.66, 0.0021, 1],[0.73,-0.0019, 0],[0.90,-0.0016,-1],[1.01, 0.0010, 0]];
function buildPath(){
  const rnd = mulberry32(20261216);
  const price=[], desired=[]; let p=100;
  for(let i=0;i<N;i++){
    const f=i/N, r=REGIMES.find(r=>f<r[0])||REGIMES[REGIMES.length-1];
    const wave=Math.sin(i/9.5)*0.0011+Math.sin(i/23)*0.0009;
    p*=1+r[1]+wave+(rnd()-0.5)*0.0038;
    price.push(p); desired.push(r[2]);
  }
  // EMA21 bands (illustrative) + UT trailing line
  const k=2/22; let eu=null, el=null, ut=null; const upper=[],lower=[],utLine=[];
  for(let i=0;i<N;i++){
    const hi=price[i]*1.0022, lo=price[i]*0.9978;
    eu=eu==null?hi:eu+(hi-eu)*k; el=el==null?lo:el+(lo-el)*k;
    upper.push(eu); lower.push(el);
    if(i%2===0||ut==null){
      const cand=desired[i]>=0?price[i]*0.9915:price[i]*1.0085;
      ut=ut==null?cand:(desired[i]>=0?Math.max(ut,cand):Math.min(ut,cand));
      if(Math.abs(price[i]/ut-1)>0.02) ut=cand;
    }
    utLine.push(ut);
  }
  return {price,desired,upper,lower,utLine};
}
const PATH = buildPath();

function simulate(stopPct, bePct, trailPct){
  const {price,desired}=PATH;
  const stop=new Array(N).fill(null), equity=new Array(N).fill(0), markers=[];
  let pos=0, entry=0, best=0, curStop=0, ret=0, peak=0, dd=0, trades=0, wins=0, blocked=0;
  for(let i=0;i<N;i++){
    const p=price[i], d=desired[i];
    if(pos){
      const hit = pos>0 ? p<=curStop : p>=curStop;
      if(hit){
        const r=pos*(curStop-entry)/entry; ret+=r; trades++; wins+=r>0;
        markers.push({i,type:'exit'}); blocked=pos; pos=0;
      } else {
        best = pos>0?Math.max(best,p):Math.min(best,p);
        if(bePct>0 && pos*(best-entry)/entry >= bePct/100){
          let cand = entry;
          if(trailPct>0) cand = pos>0 ? Math.max(entry,best*(1-trailPct/100))
                                      : Math.min(entry,best*(1+trailPct/100));
          curStop = pos>0?Math.max(curStop,cand):Math.min(curStop,cand);
        }
        if(d!==pos){
          const r=pos*(p-entry)/entry; ret+=r; trades++; wins+=r>0;
          markers.push({i,type:'exit'}); pos=0;
        }
      }
    }
    if(blocked && d!==blocked) blocked=0;
    if(!pos && d && d!==blocked){
      pos=d; entry=p; best=p; curStop=p*(1-stopPct/100*pos);
      markers.push({i,type:pos>0?'long':'short'});
    }
    if(pos) stop[i]=curStop;
    const open = pos?pos*(p-entry)/entry:0;
    equity[i]=(ret+open)*100;
    peak=Math.max(peak,ret+open); dd=Math.min(dd,(ret+open)-peak);
  }
  return {stop,equity,markers,ret:ret*100,dd:dd*100,trades,wins};
}

/* ---------- canvas helpers ---------- */
function fitCanvas(cv){
  const r=cv.getBoundingClientRect(), dpr=Math.min(devicePixelRatio||1,2);
  cv.width=Math.max(50,r.width*dpr); cv.height=Math.max(50,r.height*dpr);
  const ctx=cv.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  return {ctx,w:r.width,h:r.height};
}
const COL={long:'rgba(51,140,237,',short:'rgba(235,98,99,',flat:'rgba(167,173,183,',
  price:'#f5f5f5',accent:'#f7931a',band:'rgba(247,147,26,',ut:'rgba(120,200,255,',grid:'rgba(255,255,255,.06)'};
function drawScene(ctx,w,h,sim,head,opts={}){
  const {price,desired,upper,lower,utLine}=PATH;
  const pad={l:8,r:44,t:14,b:16}, iw=w-pad.l-pad.r, ih=h-pad.t-pad.b;
  let lo=Infinity,hi=-Infinity;
  for(let i=0;i<N;i++){lo=Math.min(lo,lower[i]);hi=Math.max(hi,upper[i]);}
  const span=(hi-lo)*1.12, mid=(hi+lo)/2; lo=mid-span/2; hi=mid+span/2;
  const X=i=>pad.l+iw*i/(N-1), Y=v=>pad.t+ih*(1-(v-lo)/(hi-lo));
  ctx.clearRect(0,0,w,h);
  // grid + price labels
  ctx.strokeStyle=COL.grid; ctx.fillStyle='rgba(167,173,183,.85)';
  ctx.font='10px ui-monospace,Menlo,monospace'; ctx.lineWidth=1;
  for(let g=0;g<=4;g++){const v=lo+(hi-lo)*g/4,y=Y(v);
    ctx.beginPath();ctx.moveTo(pad.l,y);ctx.lineTo(w-pad.r,y);ctx.stroke();
    ctx.fillText(v.toFixed(0),w-pad.r+6,y+3);}
  const upto=Math.min(N-1,Math.floor(head)), frac=head-upto;
  // signal shading
  let segStart=0;
  for(let i=1;i<=upto+1;i++){
    if(i===upto+1||desired[i]!==desired[segStart]){
      const d=desired[segStart];
      ctx.fillStyle=(d>0?COL.long:d<0?COL.short:COL.flat)+'0.13)';
      ctx.fillRect(X(segStart),pad.t,X(Math.min(i,upto))-X(segStart)+2,ih);
      segStart=i;
    }
  }
  // phase highlight
  if(opts.highlight){
    const [a,b]=opts.highlight;
    ctx.fillStyle='rgba(247,147,26,.10)';
    ctx.fillRect(X(a),pad.t,X(b)-X(a),ih);
    ctx.strokeStyle='rgba(247,147,26,.55)'; ctx.setLineDash([4,4]);
    ctx.strokeRect(X(a),pad.t,X(b)-X(a),ih); ctx.setLineDash([]);
  }
  const line=(series,color,width,dash)=>{
    ctx.strokeStyle=color; ctx.lineWidth=width; ctx.setLineDash(dash||[]);
    ctx.beginPath();
    for(let i=0;i<=upto;i++){const x=X(i),y=Y(series[i]); i?ctx.lineTo(x,y):ctx.moveTo(x,y);}
    if(frac>0&&upto<N-1){const v=series[upto]+(series[upto+1]-series[upto])*frac;
      ctx.lineTo(X(upto+frac),Y(v));}
    ctx.stroke(); ctx.setLineDash([]);
  };
  // EMA band fill
  ctx.beginPath();
  for(let i=0;i<=upto;i++){const x=X(i),y=Y(upper[i]); i?ctx.lineTo(x,y):ctx.moveTo(x,y);}
  for(let i=upto;i>=0;i--) ctx.lineTo(X(i),Y(lower[i]));
  ctx.closePath(); ctx.fillStyle=COL.band+'0.10)'; ctx.fill();
  line(upper,COL.band+'0.45)',1); line(lower,COL.band+'0.45)',1);
  line(utLine,COL.ut+'0.8)',1.4,[5,4]);
  // trailing stop (segments where live)
  ctx.strokeStyle=COL.accent; ctx.lineWidth=1.8; ctx.setLineDash([6,4]);
  ctx.beginPath(); let pen=false;
  for(let i=0;i<=upto;i++){
    if(sim.stop[i]==null){pen=false;continue;}
    const x=X(i),y=Y(sim.stop[i]); pen?ctx.lineTo(x,y):ctx.moveTo(x,y); pen=true;
  }
  ctx.stroke(); ctx.setLineDash([]);
  // price with glow
  ctx.shadowColor='rgba(247,147,26,.55)'; ctx.shadowBlur=8;
  line(price,COL.price,2.2); ctx.shadowBlur=0;
  // markers
  for(const m of sim.markers){
    if(m.i>head) continue;
    const age=Math.min(1,(head-m.i)/6), s=0.4+0.6*age, x=X(m.i), y=Y(price[m.i]);
    ctx.save(); ctx.translate(x,y); ctx.scale(s,s); ctx.globalAlpha=age;
    ctx.fillStyle=m.type==='long'?'#338ced':m.type==='short'?'#eb6263':'#a7adb7';
    ctx.strokeStyle='#0b0e13'; ctx.lineWidth=1.4;
    ctx.beginPath();
    if(m.type==='long'){ctx.moveTo(0,10);ctx.lineTo(-6,20);ctx.lineTo(6,20);}
    else if(m.type==='short'){ctx.moveTo(0,-10);ctx.lineTo(-6,-20);ctx.lineTo(6,-20);}
    else {ctx.moveTo(-5,-5);ctx.lineTo(5,5);ctx.moveTo(5,-5);ctx.lineTo(-5,5);
      ctx.strokeStyle='#a7adb7';ctx.lineWidth=2.4;ctx.stroke();ctx.restore();continue;}
    ctx.closePath(); ctx.fill(); ctx.stroke(); ctx.restore();
  }
  // playhead
  if(opts.playhead!==false && head<N-1){
    const i=Math.min(upto,N-2), v=price[i]+(price[i+1]-price[i])*frac;
    const x=X(head), y=Y(v), pulse=REDUCED?0:(performance.now()/450)%1;
    ctx.strokeStyle='rgba(247,147,26,.35)'; ctx.beginPath();
    ctx.moveTo(x,pad.t); ctx.lineTo(x,pad.t+ih); ctx.stroke();
    ctx.beginPath(); ctx.arc(x,y,4+pulse*9,0,7);
    ctx.strokeStyle=`rgba(247,147,26,${0.55*(1-pulse)})`; ctx.lineWidth=2; ctx.stroke();
    ctx.beginPath(); ctx.arc(x,y,4,0,7); ctx.fillStyle=COL.accent; ctx.fill();
    ctx.strokeStyle='#0b0e13'; ctx.lineWidth=1.5; ctx.stroke();
  }
  return {X,Y,pad,iw,ih};
}

/* ---------- hero animation ---------- */
const heroSim = simulate(1,1,0.5);
(function hero(){
  const cv=document.getElementById('hero-canvas'); if(!cv) return;
  let dims=fitCanvas(cv);
  addEventListener('resize',()=>{dims=fitCanvas(cv); if(REDUCED) drawScene(dims.ctx,dims.w,dims.h,heroSim,N-1,{playhead:false});});
  if(REDUCED){ drawScene(dims.ctx,dims.w,dims.h,heroSim,N-1,{playhead:false}); return; }
  const LOOP=15000, HOLD=1800; let start=performance.now(), visible=true;
  new IntersectionObserver(e=>visible=e[0].isIntersecting).observe(cv);
  (function frame(now){
    requestAnimationFrame(frame);
    if(!visible) { start+=16.7; return; }
    const t=(now-start)%(LOOP+HOLD);
    const head=t<LOOP ? (t/LOOP)*(N-1) : N-1;
    drawScene(dims.ctx,dims.w,dims.h,heroSim,head);
    if(t>=LOOP){ // fade veil during hold/reset
      const a=Math.min(1,(t-LOOP)/HOLD*1.4);
      dims.ctx.fillStyle=`rgba(11,14,19,${a*0.55})`;
      dims.ctx.fillRect(0,0,dims.w,dims.h);
    }
  })(start);
})();

/* ---------- particles ---------- */
(function particles(){
  if(REDUCED) return;
  const cv=document.getElementById('particles'); if(!cv) return;
  const ctx=cv.getContext('2d'); let w,h,pts=[];
  function size(){const r=cv.parentElement.getBoundingClientRect();w=cv.width=r.width;h=cv.height=r.height;
    pts=Array.from({length:Math.min(70,w/16)},()=>({x:Math.random()*w,y:Math.random()*h,
      r:Math.random()*1.6+0.4,s:Math.random()*0.22+0.05,o:Math.random()*0.5+0.15}));}
  size(); addEventListener('resize',size);
  let mx=0.5; cv.parentElement.addEventListener('pointermove',e=>{mx=e.clientX/innerWidth;});
  (function frame(){
    requestAnimationFrame(frame);
    ctx.clearRect(0,0,w,h);
    for(const p of pts){
      p.y-=p.s; p.x+=Math.sin(p.y/60)*0.12+(mx-0.5)*0.25;
      if(p.y<-4){p.y=h+4;p.x=Math.random()*w;}
      ctx.beginPath();ctx.arc(p.x,p.y,p.r,0,7);
      ctx.fillStyle=`rgba(247,180,90,${p.o})`;ctx.fill();
    }
  })();
})();

/* ---------- ticker ---------- */
(function ticker(){
  const items=['EMA21 HA BANDS','CONFIRM <b>2 CANDLES</b>','UT BOT 30M','STOP <b>1%</b>',
    'BREAKEVEN <b>+1%</b>','TRAIL <b>0.5%</b>','MARGIN <b>MAX(50, 60%)</b>','<b>10X</b> ISOLATED',
    'ZERO GAS','ZERO FEES','MCP CONTROL','<b>96</b> TESTS'];
  const html=items.map(i=>`<span>${i}</span>`).join('<span>◆</span>');
  document.getElementById('ticker-track').innerHTML=html+'<span>◆</span>'+html+'<span>◆</span>';
})();

/* ---------- counters + reveal ---------- */
const revealIO=new IntersectionObserver(es=>es.forEach(e=>{
  if(e.isIntersecting){e.target.classList.add('in');revealIO.unobserve(e.target);}
}),{threshold:0.12});
document.querySelectorAll('.reveal').forEach(el=>revealIO.observe(el));
(function counters(){
  const els=document.querySelectorAll('[data-count]');
  function run(el){
    const target=parseFloat(el.dataset.count), dec=+(el.dataset.decimals||0), suf=el.dataset.suffix||'';
    if(REDUCED){el.textContent=target.toFixed(dec)+suf;return;}
    const t0=performance.now(), dur=1400;
    (function step(now){
      const f=Math.min(1,(now-t0)/dur), ease=1-Math.pow(1-f,3);
      el.textContent=(target*ease).toFixed(dec)+suf;
      if(f<1) requestAnimationFrame(step);
    })(t0);
  }
  const io=new IntersectionObserver(es=>es.forEach(e=>{
    if(e.isIntersecting){run(e.target);io.unobserve(e.target);}
  }),{threshold:0.4});
  els.forEach(el=>io.observe(el));
})();

/* ---------- phases (sticky scroll story) ---------- */
(function phases(){
  const cv=document.getElementById('phase-canvas'); if(!cv) return;
  const ranges=[[0,70],[55,105],[95,125],[120,150],[145,180],[175,205]];
  let dims=fitCanvas(cv), current=0;
  function draw(){
    drawScene(dims.ctx,dims.w,dims.h,heroSim,N-1,{playhead:false,highlight:ranges[current]});
  }
  addEventListener('resize',()=>{dims=fitCanvas(cv);draw();});
  draw();
  const steps=document.querySelectorAll('.phase-step');
  const io=new IntersectionObserver(es=>es.forEach(e=>{
    if(e.isIntersecting){
      current=+e.target.dataset.phase;
      steps.forEach(s=>s.classList.toggle('active',+s.dataset.phase===current));
      draw();
    }
  }),{rootMargin:'-38% 0px -38% 0px'});
  steps.forEach(s=>io.observe(s));
  steps[0].classList.add('active');
})();

/* ---------- playground ---------- */
(function playground(){
  const cv=document.getElementById('pg-canvas'); if(!cv) return;
  const $=id=>document.getElementById(id);
  const sliders={stop:$('pg-stop'),be:$('pg-be'),trail:$('pg-trail')};
  let dims=fitCanvas(cv);
  function fmt(v){return (+v).toFixed(1)+'%';}
  function draw(){
    const s=+sliders.stop.value,b=+sliders.be.value,t=+sliders.trail.value;
    $('pg-stop-v').textContent=fmt(s);
    $('pg-be-v').textContent=b===0?I18N[LANG]['pg.off']:fmt(b);
    $('pg-trail-v').textContent=t===0?I18N[LANG]['pg.off']:fmt(t);
    const sim=simulate(s,b,t);
    const {ctx,w,h}=dims;
    const split=h*0.68;
    // price + stop (top), equity (bottom)
    ctx.save(); ctx.beginPath(); ctx.rect(0,0,w,split); ctx.clip();
    ctx.translate(0,0);
    drawScene(ctx,w,split+16,sim,N-1,{playhead:false});
    ctx.restore();
    ctx.strokeStyle='rgba(255,255,255,.12)';ctx.beginPath();
    ctx.moveTo(8,split+6);ctx.lineTo(w-44,split+6);ctx.stroke();
    const eq=sim.equity, lo=Math.min(0,...eq), hi=Math.max(0,...eq), span=(hi-lo)||1;
    const pad={l:8,r:44}, iw=w-pad.l-pad.r, top=split+14, ih=h-top-10;
    const X=i=>pad.l+iw*i/(N-1), Y=v=>top+ih*(1-(v-lo)/span);
    ctx.beginPath();
    eq.forEach((v,i)=>i?ctx.lineTo(X(i),Y(v)):ctx.moveTo(X(i),Y(v)));
    ctx.strokeStyle=sim.ret>=0?'#0aac23':'#eb6263'; ctx.lineWidth=2.2; ctx.stroke();
    ctx.lineTo(X(N-1),Y(0)); ctx.lineTo(X(0),Y(0)); ctx.closePath();
    ctx.fillStyle=sim.ret>=0?'rgba(10,172,35,.13)':'rgba(235,98,99,.13)'; ctx.fill();
    ctx.strokeStyle='rgba(167,173,183,.5)';ctx.setLineDash([4,4]);ctx.beginPath();
    ctx.moveTo(pad.l,Y(0));ctx.lineTo(w-pad.r,Y(0));ctx.stroke();ctx.setLineDash([]);
    ctx.fillStyle='rgba(167,173,183,.9)';ctx.font='10px ui-monospace,Menlo,monospace';
    ctx.fillText('EQ',w-pad.r+6,Y(eq[N-1])+3);
    const sign=v=>(v>=0?'+':'')+v.toFixed(1)+'%';
    $('pg-ret').textContent=sign(sim.ret);
    $('pg-ret').style.color=sim.ret>=0?'var(--good)':'var(--bad)';
    $('pg-dd').textContent=sim.dd.toFixed(1)+'%';
    $('pg-trades').textContent=sim.trades+' · '+(sim.trades?Math.round(sim.wins/sim.trades*100):0)+'%';
  }
  Object.values(sliders).forEach(sl=>sl.addEventListener('input',()=>{
    document.querySelectorAll('.chip').forEach(c=>c.classList.remove('active'));
    draw();
  }));
  const presets={stop:[1,0,0],be:[1,1,0],trail:[1,1,0.5]};
  document.querySelectorAll('.chip').forEach(ch=>ch.addEventListener('click',()=>{
    document.querySelectorAll('.chip').forEach(c=>c.classList.toggle('active',c===ch));
    const [s,b,t]=presets[ch.dataset.preset];
    sliders.stop.value=s; sliders.be.value=b; sliders.trail.value=t;
    draw();
  }));
  addEventListener('resize',()=>{dims=fitCanvas(cv);draw();});
  draw();
  window.__pgDraw=draw;
})();

/* ---------- chat reveal ---------- */
(function chat(){
  const bubbles=document.querySelectorAll('[data-chat]');
  if(REDUCED){bubbles.forEach(b=>b.classList.add('show'));return;}
  const io=new IntersectionObserver(es=>es.forEach(e=>{
    if(!e.isIntersecting) return; io.disconnect();
    bubbles.forEach((b,i)=>setTimeout(()=>b.classList.add('show'),350+i*750));
  }),{threshold:0.35});
  const el=document.getElementById('chat'); if(el) io.observe(el);
})();

/* ---------- code tabs + copy ---------- */
(function tabs(){
  const tabs=document.querySelectorAll('.tab'), panes=document.querySelectorAll('.tabpane');
  tabs.forEach(t=>t.addEventListener('click',()=>{
    tabs.forEach(x=>x.classList.toggle('active',x===t));
    panes.forEach(p=>p.classList.toggle('active',p.dataset.pane===t.dataset.tab));
  }));
  const btn=document.getElementById('copy-btn');
  btn.addEventListener('click',async()=>{
    const pane=document.querySelector('.tabpane.active code');
    try{ await navigator.clipboard.writeText(pane.textContent); }catch(e){}
    const old=btn.textContent; btn.textContent=I18N[LANG]['qs.copied'];
    setTimeout(()=>btn.textContent=I18N[LANG]['qs.copy'],1400);
  });
})();

applyLang(LANG);
if(window.__pgDraw) window.__pgDraw();
document.querySelectorAll('.lang button').forEach(b=>
  b.addEventListener('click',()=>{ if(window.__pgDraw) window.__pgDraw(); }));
