/**
 * Caderno Cultural: script da planilha.
 * Faz três coisas, sem IA:
 *  1. grava os cliques dos botões do e-mail (avaliações);
 *  2. entrega as avaliações para a coleta diária no GitHub;
 *  3. envia o e-mail quinzenal a partir de data/caderno.json.
 *
 * Instalação: ver README.md, passo 3.
 */

const CONFIG = {
  APP_URL: '',               // cole aqui o endereço do app da Web (termina em /exec), passo 4.6 do README
  DADOS_URL: 'https://raw.githubusercontent.com/diego-sza/caderno-cultural/main/data/caderno.json',
  DESTINATARIOS: '',          // vazio = seu próprio e-mail; para incluir mais alguém: 'voce@gmail.com, outra@gmail.com'
  DIA_ENVIO: ScriptApp.WeekDay.WEDNESDAY,
  HORA_ENVIO: 20,
  INTERVALO_DIAS: 14,
};

const ABAS = {
  avaliacoes: ['quando', 'item', 'titulo', 'resposta'],
  pessoas: ['quando', 'id', 'nome', 'acao'],
  itens: ['enviado_em', 'item', 'titulo', 'diretores', 'tracos'],
};

const RESPOSTAS = {
  imperdivel: 'Imperdível', curioso: 'Curioso', nao: 'Não é pra mim', conheco: 'Já conheço',
  excelente: 'Excelente', bom: 'Bom', ok: 'Ok', naogostei: 'Não gostei',
};

// ---------- instalação ----------

function setup() {
  const ss = SpreadsheetApp.getActive();
  Object.keys(ABAS).forEach(nome => {
    let aba = ss.getSheetByName(nome);
    if (!aba) aba = ss.insertSheet(nome);
    if (aba.getLastRow() === 0) {
      aba.appendRow(ABAS[nome]);
      aba.setFrozenRows(1);
    }
  });
  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('CHAVE')) {
    props.setProperty('CHAVE', Utilities.getUuid().replace(/-/g, ''));
  }
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('enviarSeForQuinzena').timeBased()
    .onWeekDay(CONFIG.DIA_ENVIO).atHour(CONFIG.HORA_ENVIO).create();
  Logger.log('Pronto. Sua chave secreta (FEEDBACK_KEY): ' + props.getProperty('CHAVE'));
}

function mostrarChave() {
  Logger.log(PropertiesService.getScriptProperties().getProperty('CHAVE'));
}

// ---------- web app (botões e exportação) ----------

function doGet(e) {
  const p = e.parameter || {};
  if (p.k !== chave_()) return pagina_('Link inválido', '<p>Este link não é válido.</p>');
  if (p.a === 'export') return json_(exportar_());
  if (p.a === 'ver') return HtmlService.createHtmlOutput(montarEmail_(lerDados_(), true))
    .setTitle('Caderno Cultural').addMetaTag('viewport', 'width=device-width, initial-scale=1');
  if (p.a === 'r') return avaliar_(p);
  if (p.a === 'p') return pessoa_(p);
  return pagina_('Caderno Cultural', '<p>Nada para fazer aqui.</p>');
}

function avaliar_(p) {
  if (!RESPOSTAS[p.r]) return pagina_('Ops', '<p>Resposta desconhecida.</p>');
  const it = buscarItem_(p.id);
  const titulo = it ? it.titulo : (p.id || '');
  if (p.r !== 'conheco') aba_('avaliacoes').appendRow([new Date(), p.id, titulo, p.r]);

  let corpo = '';
  if (p.r === 'conheco') {
    corpo = '<p class="pergunta">E o que você achou?</p><div class="botoes">' +
      ['excelente', 'bom', 'ok', 'naogostei'].map(r => botao_(RESPOSTAS[r], link_({ a: 'r', id: p.id, r: r }))).join('') +
      '</div>';
  } else {
    corpo = '<p class="feito">Registrado: <b>' + RESPOSTAS[p.r] + '</b></p>';
    if (p.r === 'imperdivel') corpo += '<p class="nota">Vai entrar nos lembretes quando houver data e sala.</p>';
    const diretores = it ? it.diretores : [];
    if (diretores.length && p.r !== 'naogostei') {
      corpo += '<p class="pergunta">Quer acompanhar quem dirigiu?</p>' + diretores.map(d =>
        '<div class="pessoa"><span>' + esc_(d.nome) + '</span><div class="botoes">' +
        botao_('Seguir', link_({ a: 'p', pid: d.id, nome: d.nome, acao: 'seguir' })) +
        botao_('Silenciar', link_({ a: 'p', pid: d.id, nome: d.nome, acao: 'silenciar' }), true) +
        '</div></div>').join('');
    }
    corpo += '<p class="nota">Mudou de ideia? É só clicar em outra opção no e-mail; vale a última.</p>';
  }
  return pagina_(titulo, corpo);
}

function pessoa_(p) {
  if (['seguir', 'silenciar'].indexOf(p.acao) < 0) return pagina_('Ops', '<p>Ação desconhecida.</p>');
  aba_('pessoas').appendRow([new Date(), p.pid, p.nome || '', p.acao]);
  const msg = p.acao === 'seguir'
    ? 'Você vai saber de tudo que <b>' + esc_(p.nome) + '</b> lançar.'
    : '<b>' + esc_(p.nome) + '</b> não vai mais aparecer no caderno.';
  return pagina_(p.nome || 'Pronto', '<p class="feito">' + msg + '</p>');
}

function exportar_() {
  const itens = {};
  linhas_('itens').forEach(r => { itens[r[1]] = r; });
  const ultima = {};
  linhas_('avaliacoes').forEach(r => { ultima[r[1]] = r; });
  const avaliacoes = Object.keys(ultima).map(id => {
    const it = itens[id];
    return {
      item: id,
      resposta: ultima[id][3],
      diretores: it ? JSON.parse(it[3] || '[]').map(d => String(d.id)) : [],
      tracos: it ? JSON.parse(it[4] || '[]') : [],
    };
  });
  const pessoas = linhas_('pessoas').map(r => ({ id: String(r[1]), acao: r[3] }));
  return { avaliacoes: avaliacoes, pessoas: pessoas };
}

// ---------- e-mail ----------

function enviarSeForQuinzena() {
  const props = PropertiesService.getScriptProperties();
  const ultimo = Number(props.getProperty('ULTIMO_ENVIO') || 0);
  const dias = (Date.now() - ultimo) / 86400000;
  if (dias < CONFIG.INTERVALO_DIAS - 1) return;
  enviarCaderno();
}

function enviarCaderno() {
  const dados = lerDados_();
  const html = montarEmail_(dados, false);
  const para = CONFIG.DESTINATARIOS || Session.getEffectiveUser().getEmail();
  const s = dados.secoes;
  const n = s.ultima_chance.length + s.quinzena.length + s.radar.length;
  MailApp.sendEmail({
    to: para,
    subject: 'Caderno Cultural · ' + periodo_() + (n ? '' : ' · quinzena sem destaques'),
    htmlBody: html,
    name: 'Caderno Cultural',
  });
  registrarItens_(dados);
  PropertiesService.getScriptProperties().setProperty('ULTIMO_ENVIO', String(Date.now()));
}

function lerDados_() {
  const r = UrlFetchApp.fetch(CONFIG.DADOS_URL + '?t=' + Date.now(), { muteHttpExceptions: true });
  if (r.getResponseCode() !== 200) throw new Error('Não consegui ler caderno.json (' + r.getResponseCode() + ')');
  const d = JSON.parse(r.getContentText());
  d.secoes.ultima_chance = d.secoes.ultima_chance || [];
  return d;
}

function registrarItens_(dados) {
  const aba = aba_('itens');
  const agora = new Date();
  const s = dados.secoes;
  [].concat(s.ultima_chance, s.quinzena, s.radar).forEach(it => {
    aba.appendRow([agora, it.id, it.titulo, JSON.stringify(it.diretores || []), JSON.stringify(it.tracos || [])]);
  });
}

function buscarItem_(id) {
  const linhas = linhas_('itens');
  for (let i = linhas.length - 1; i >= 0; i--) {
    if (linhas[i][1] === id) return { titulo: linhas[i][2], diretores: JSON.parse(linhas[i][3] || '[]') };
  }
  return null;
}

// Cores e tipos do e-mail (um só lugar para ajustar)
const T = {
  fundo: '#f4f2ee', papel: '#ffffff', tinta: '#1b1d22', suave: '#5d6270', linha: '#e3e0da',
  acento: '#1f4e5f', urgente: '#a4361f', fonte: "-apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif",
};

function montarEmail_(dados, noNavegador) {
  const s = dados.secoes;
  const total = s.ultima_chance.length + s.quinzena.length + s.radar.length;
  let h = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
    '<meta name="color-scheme" content="light"></head>' +
    '<body style="margin:0;padding:0;background:' + T.fundo + ';">' +
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:' + T.fundo + ';"><tr><td align="center" style="padding:24px 12px;">' +
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:620px;font-family:' + T.fonte + ';color:' + T.tinta + ';">';

  h += '<tr><td style="padding:0 4px 20px;">' +
    '<div style="font-size:13px;letter-spacing:.02em;color:' + T.suave + ';">' + periodo_() + '</div>' +
    '<div style="font-size:28px;font-weight:700;line-height:1.15;margin-top:4px;">Caderno Cultural</div>' +
    '<div style="font-size:15px;color:' + T.suave + ';margin-top:6px;">' + resumo_(s) + '</div></td></tr>';

  if (!total) {
    h += cartao_('<p style="margin:0;font-size:15px;line-height:1.5;">Nada passou do corte nesta quinzena. Melhor um e-mail curto que uma lista de itens medianos.</p>');
  }
  h += secao_('Última chance', 'Acaba nesta quinzena', s.ultima_chance, true);
  h += secao_('Nesta quinzena', 'Estreias e sessões com data', s.quinzena, false);
  h += secao_('No radar', 'Sem pressa: anunciados ou estreando mais adiante', s.radar, false);

  const atraso = (Date.now() - new Date(dados.gerado_em).getTime()) / 86400000;
  let rodape = '';
  if (atraso > 3) rodape += '<p style="color:' + T.urgente + ';">A coleta não roda há ' + Math.floor(atraso) + ' dias. Vale olhar a aba Actions no GitHub.</p>';
  if ((dados.erros || []).length) rodape += '<p>' + dados.erros.length + ' itens deram erro na última coleta.</p>';
  if (!noNavegador) rodape += '<p><a href="' + link_({ a: 'ver' }) + '" style="color:' + T.acento + ';">Abrir no navegador</a></p>';
  rodape += '<p>Dados de filmes: TMDB. Este projeto usa a API do TMDB, mas não é endossado nem certificado pelo TMDB.</p>';
  h += '<tr><td style="padding:20px 4px 0;font-size:12px;line-height:1.5;color:' + T.suave + ';">' + rodape + '</td></tr>';
  h += '</table></td></tr></table></body></html>';
  return h;
}

function secao_(titulo, subtitulo, itens, urgente) {
  if (!itens.length) return '';
  const cor = urgente ? T.urgente : T.tinta;
  let h = '<tr><td style="padding:16px 4px 10px;">' +
    '<div style="font-size:19px;font-weight:700;color:' + cor + ';">' + titulo + '</div>' +
    '<div style="font-size:13px;color:' + T.suave + ';margin-top:2px;">' + subtitulo + '</div></td></tr>';
  itens.forEach(it => { h += cartao_(item_(it, urgente)); });
  return h;
}

function cartao_(conteudo) {
  return '<tr><td style="padding:0 0 12px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" ' +
    'style="background:' + T.papel + ';border:1px solid ' + T.linha + ';border-radius:10px;"><tr><td style="padding:16px;">' +
    conteudo + '</td></tr></table></td></tr>';
}

function item_(it, urgente) {
  const meta = [];
  if (it.diretores && it.diretores.length) meta.push('Dir. ' + it.diretores.map(d => esc_(d.nome)).join(', '));
  if (it.ano) meta.push(it.ano);
  if (it.duracao) meta.push(it.duracao + ' min');
  if (it.paises && it.paises.length) meta.push(it.paises.slice(0, 2).join('/'));
  const original = it.titulo_original && it.titulo_original !== it.titulo
    ? '<div style="font-size:13px;color:' + T.suave + ';font-style:italic;">' + esc_(it.titulo_original) + '</div>' : '';
  const quando = it.data_br ? (dataCurta_(it.data_br) + (it.sala ? ' · ' + esc_(it.sala) : '')) : 'Sem data no Brasil';
  const etiquetas = (it.descoberta ? etiqueta_('Descoberta', T.acento) : '') +
    etiqueta_(quando, urgente ? T.urgente : T.tinta);

  const poster = it.poster
    ? '<td width="72" valign="top" style="padding-right:14px;"><img src="' + it.poster + '" width="72" alt="" style="display:block;border-radius:6px;width:72px;height:auto;"></td>'
    : '';
  const botoes = ['imperdivel', 'curioso', 'nao'].map((r, i) =>
    botaoEmail_(RESPOSTAS[r], link_({ a: 'r', id: it.id, r: r }), i === 0)).join('') +
    '<a href="' + link_({ a: 'r', id: it.id, r: 'conheco' }) + '" style="display:inline-block;font-size:13px;color:' + T.suave + ';padding:8px 4px;">Já conheço</a>';

  return '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>' + poster +
    '<td valign="top">' +
    '<div style="margin-bottom:6px;">' + etiquetas + '</div>' +
    '<a href="' + it.link + '" style="font-size:18px;font-weight:700;line-height:1.25;color:' + T.tinta + ';text-decoration:none;">' + esc_(it.titulo) + '</a>' +
    original +
    '<div style="font-size:13px;color:' + T.suave + ';margin-top:4px;">' + meta.join(' · ') + '</div>' +
    (it.motivos && it.motivos.length ? '<div style="font-size:13px;color:' + T.acento + ';margin-top:8px;">Por que está aqui: ' + esc_(it.motivos.join('; ')) + '</div>' : '') +
    (it.curadoria ? '<div style="font-size:15px;line-height:1.5;margin-top:8px;">' + esc_(it.curadoria) + '</div>' : '') +
    (it.sinopse ? '<div style="font-size:14px;line-height:1.5;color:#3a3d45;margin-top:8px;">' + esc_(it.sinopse) + '</div>' : '') +
    '</td></tr></table>' +
    '<div style="margin-top:14px;border-top:1px solid ' + T.linha + ';padding-top:12px;">' + botoes + '</div>';
}

function etiqueta_(texto, cor) {
  return '<span style="display:inline-block;font-size:12px;font-weight:600;color:' + cor + ';border:1px solid ' + cor +
    ';border-radius:99px;padding:2px 9px;margin:0 6px 4px 0;">' + texto + '</span>';
}

function botaoEmail_(texto, url, primario) {
  const estilo = primario
    ? 'background:' + T.acento + ';color:#ffffff;border:1px solid ' + T.acento + ';'
    : 'background:#ffffff;color:' + T.tinta + ';border:1px solid #c9c5bd;';
  return '<a href="' + url + '" style="display:inline-block;' + estilo +
    'font-size:14px;font-weight:600;text-decoration:none;border-radius:8px;padding:9px 14px;margin:0 6px 6px 0;">' + texto + '</a>';
}

function resumo_(s) {
  const partes = [];
  if (s.ultima_chance.length) partes.push(s.ultima_chance.length + ' em última chance');
  if (s.quinzena.length) partes.push(s.quinzena.length + ' nesta quinzena');
  if (s.radar.length) partes.push(s.radar.length + ' no radar');
  return partes.length ? partes.join(' · ') : 'Quinzena sem destaques';
}

// ---------- página de confirmação ----------

function pagina_(titulo, corpo) {
  const css = 'body{margin:0;background:' + T.fundo + ';font-family:' + T.fonte + ';color:' + T.tinta + '}' +
    '.c{max-width:480px;margin:0 auto;padding:40px 20px}h1{font-size:22px;line-height:1.25;margin:0 0 18px}' +
    '.feito{font-size:17px}.nota{font-size:14px;color:' + T.suave + ';line-height:1.5}' +
    '.pergunta{font-size:15px;font-weight:600;margin:24px 0 10px}' +
    '.botoes a{display:inline-block;font-size:15px;font-weight:600;text-decoration:none;border-radius:8px;padding:11px 16px;margin:0 8px 8px 0;' +
    'background:' + T.acento + ';color:#fff;border:1px solid ' + T.acento + '}' +
    '.botoes a.sec{background:#fff;color:' + T.tinta + ';border-color:#c9c5bd}' +
    '.pessoa{background:#fff;border:1px solid ' + T.linha + ';border-radius:10px;padding:12px 14px;margin-bottom:10px}' +
    '.pessoa span{display:block;font-weight:600;margin-bottom:8px}';
  return HtmlService.createHtmlOutput('<style>' + css + '</style><div class="c"><h1>' + esc_(titulo) + '</h1>' + corpo + '</div>')
    .setTitle('Caderno Cultural').addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

function botao_(texto, url, secundario) {
  return '<a href="' + url + '" target="_top"' + (secundario ? ' class="sec"' : '') + '>' + texto + '</a>';
}

// ---------- utilidades ----------

function chave_() { return PropertiesService.getScriptProperties().getProperty('CHAVE'); }

function link_(params) {
  params.k = chave_();
  const q = Object.keys(params).map(k => k + '=' + encodeURIComponent(params[k])).join('&');
  return (CONFIG.APP_URL || ScriptApp.getService().getUrl()) + '?' + q;
}

function aba_(nome) { return SpreadsheetApp.getActive().getSheetByName(nome); }

function linhas_(nome) {
  const aba = aba_(nome);
  if (!aba || aba.getLastRow() < 2) return [];
  return aba.getRange(2, 1, aba.getLastRow() - 1, aba.getLastColumn()).getValues();
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function esc_(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
const DIAS = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];

function dataCurta_(iso) {
  const p = iso.split('-').map(Number);
  const d = new Date(p[0], p[1] - 1, p[2]);
  return DIAS[d.getDay()] + ', ' + d.getDate() + ' ' + MESES[d.getMonth()];
}

function periodo_() {
  const ini = new Date();
  const fim = new Date(ini.getTime() + 14 * 86400000);
  return ini.getDate() + ' ' + MESES[ini.getMonth()] + ' – ' + fim.getDate() + ' ' + MESES[fim.getMonth()];
}
