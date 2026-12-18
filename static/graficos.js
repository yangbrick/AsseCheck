// AsseCheck 1.11 (cada cartão com o seu gráfico desde a 1.16): gráficos que abrem ao clicar nos cartões do início (SVG puro, sem bibliotecas)
(function () {
  var fonte = document.getElementById('dados-graficos');
  if (!fonte) return;
  var D = JSON.parse(fonte.textContent || '{}');
  var dica = document.getElementById('dica-grafico');
  var CORES = { concluida: '#2e9e5b', andamento: '#e0a800', pendente: '#9aa8b8' };
  var NOMES = { concluida: 'Concluídas', andamento: 'Em andamento', pendente: 'Não iniciadas' };
  var TITULOS = {
    pendentes: 'Empresas pendentes', concluidas: 'Empresas concluídas', andamento: 'Em andamento',
    nao_iniciadas: 'Não iniciadas', tempo: 'Tempo médio por empresa'
  };

  function esc(t) { return String(t == null ? '' : t).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function pct(x) { return String(x).replace('.', ','); }
  function dur(seg) {
    if (!seg) return '—';
    var m = Math.floor(seg / 60), d = Math.floor(m / 1440); m -= d * 1440;
    var h = Math.floor(m / 60); m -= h * 60;
    return d ? d + 'd ' + h + 'h ' + (m < 10 ? '0' : '') + m + 'min' : h ? h + 'h ' + (m < 10 ? '0' : '') + m + 'min' : m + 'min';
  }

  // ---------- dica ao passar o mouse ----------
  document.addEventListener('mousemove', function (e) {
    var alvo = e.target.closest('[data-dica]');
    if (!alvo) { dica.hidden = true; return; }
    dica.innerHTML = alvo.getAttribute('data-dica');
    dica.hidden = false;
    var x = e.clientX + 14, y = e.clientY + 14, w = dica.offsetWidth, h = dica.offsetHeight;
    if (x + w > window.innerWidth - 8) x = e.clientX - w - 14;
    if (y + h > window.innerHeight - 8) y = e.clientY - h - 14;
    dica.style.left = x + 'px'; dica.style.top = y + 'px';
  });

  // ---------- rosca: progresso real do checklist (itens feitos / itens de todas as empresas) ----------
  function rosca(r) {
    var total = r.itens_total || 0, feitos = r.itens_feitos || 0, raio = 54, circ = 2 * Math.PI * raio;
    var frac = total ? feitos / total : 0, comp = frac * circ;
    var dicaTxt = '<b>Checklist</b><br>' + feitos + ' de ' + total + ' itens feitos · ' + pct(r.pct_checklist) + '%' +
      '<br>' + r.concluidas + ' de ' + r.total + ' empresa' + (r.total === 1 ? '' : 's') + ' concluída' + (r.total === 1 ? '' : 's');
    var svg = '<svg viewBox="0 0 140 140" class="rosca"><circle cx="70" cy="70" r="' + raio + '" class="rosca-fundo" data-dica="' + esc(dicaTxt) + '"/>';
    if (comp <= 0 && r.total) {  // nada marcado ainda: mostra a divisão das empresas por status
      var ac = 0;
      [['concluida', r.concluidas], ['andamento', r.andamento], ['pendente', r.nao_iniciadas]].forEach(function (p) {
        if (!p[1]) return;
        var c = p[1] / r.total * circ;
        svg += '<circle cx="70" cy="70" r="' + raio + '" class="rosca-parte" stroke="' + CORES[p[0]] + '" stroke-dasharray="0 ' + circ +
          '" data-final="' + c + ' ' + (circ - c) + '" stroke-dashoffset="' + (-ac) + '" data-dica="' + esc('<b>' + NOMES[p[0]] + '</b><br>' + p[1] + ' de ' + r.total + ' empresas') + '"/>';
        ac += c;
      });
    }
    if (comp > 0) svg += '<circle cx="70" cy="70" r="' + raio + '" class="rosca-parte" stroke="' + (frac >= 1 ? CORES.concluida : '#2f80c9') + '" ' +
      'stroke-dasharray="0 ' + circ + '" data-final="' + comp + ' ' + (circ - comp) + '" data-dica="' + esc(dicaTxt) + '"/>';
    svg += '<text x="70" y="66" class="rosca-num">' + pct(r.pct_checklist) + '%</text>' +
      '<text x="70" y="86" class="rosca-rot">do checklist</text></svg>';
    var partes = [['concluida', r.concluidas], ['andamento', r.andamento], ['pendente', r.nao_iniciadas]];
    var leg = '<ul class="legenda"><li class="leg-itens">' + feitos + ' de ' + total + ' itens</li>' + partes.map(function (p) {
      return '<li><i style="background:' + CORES[p[0]] + '"></i>' + NOMES[p[0]] + ' <b>' + p[1] + '</b></li>';
    }).join('') + '</ul>';
    return '<div class="bloco-rosca">' + svg + leg + '</div>';
  }

  // ---------- barras horizontais ----------
  function barras(linhas, max) {
    if (!linhas.length) return '<p class="vazio">Sem dados nesta competência.</p>';
    max = max || Math.max.apply(null, linhas.map(function (l) { return l.valor; })) || 1;
    return '<div class="barras">' + linhas.map(function (l, i) {
      var w = Math.max(0, Math.min(100, l.valor * 100 / max));
      return '<div class="linha-barra" data-dica="' + esc(l.dica) + '"' + (l.href ? ' data-href="' + l.href + '"' : '') + '>' +
        '<span class="rot-barra">' + esc(l.nome) + '</span>' +
        '<span class="trilho">' + (l.pilha ? l.pilha.map(function (p) {
          return '<span class="enche" style="--w:' + (p[1] * 100 / max) + '%;background:' + p[0] + ';transition-delay:' + (i * 40) + 'ms"></span>';
        }).join('') : '<span class="enche" style="--w:' + w + '%;background:' + (l.cor || 'var(--azul)') + ';transition-delay:' + (i * 40) + 'ms"></span>') +
        '</span><span class="val-barra">' + esc(l.texto) + '</span></div>';
    }).join('') + '</div>';
  }

  function linhasEquipe(metrica) {
    return (D.equipe || []).map(function (u) {
      var base = '<b>' + esc(u.nome) + '</b><br>' + u.total + ' empresa' + (u.total === 1 ? '' : 's') +
        ' · ' + u.concluidas + ' concluída' + (u.concluidas === 1 ? '' : 's') + ' · ' + u.pendentes + ' pendente' + (u.pendentes === 1 ? '' : 's') +
        '<br>Concluído: ' + pct(u.pct_concluidas) + '% · tempo médio ' + (u.tempo_medio || '—');
      var href = '/empresas?usuario=' + u.id;
      if (metrica === 'pendentes') return { nome: u.nome, valor: u.pct_pendentes, texto: pct(u.pct_pendentes) + '% · ' + u.pendentes + '/' + u.total, dica: base, cor: '#c0392b', href: href + '&status=pendentes' };
      if (metrica === 'concluidas') return {
        nome: u.nome, valor: 100, texto: pct(u.pct_concluidas) + '% · ' + u.concluidas + '/' + u.total, dica: base, href: href,
        pilha: u.total ? [[CORES.concluida, u.concluidas * 100 / u.total], [CORES.andamento, u.andamento * 100 / u.total], [CORES.pendente, u.nao_iniciadas * 100 / u.total]] : []
      };
      if (metrica === 'andamento') return { nome: u.nome, valor: u.andamento, texto: u.andamento + ' empresa' + (u.andamento === 1 ? '' : 's'), dica: base, cor: CORES.andamento, href: href + '&status=andamento' };
      if (metrica === 'nao_iniciadas') return { nome: u.nome, valor: u.nao_iniciadas, texto: u.nao_iniciadas + ' empresa' + (u.nao_iniciadas === 1 ? '' : 's'), dica: base, cor: CORES.pendente, href: href + '&status=pendente' };
      return { nome: u.nome, valor: u.tempo_medio_seg, texto: u.tempo_medio || '—', dica: base, cor: '#5b6fd6', href: href };
    });
  }

  function linhasMinhas(metrica) {
    var l = D.minhas || [];
    var filtro = { pendentes: function (t) { return t.status !== 'concluida'; }, concluidas: function (t) { return t.status === 'concluida'; },
      andamento: function (t) { return t.status === 'andamento'; }, nao_iniciadas: function (t) { return t.status === 'pendente'; },
      tempo: function (t) { return t.seg > 0; } }[metrica];
    return l.filter(filtro).map(function (t) {
      var p = t.itens ? Math.round(t.feitos * 100 / t.itens) : 0;
      var dicaTxt = '<b>' + esc(t.nome) + '</b><br>' + NOMES[t.status] .replace(/s$/, '').replace('Não iniciada', 'Não iniciada') +
        ' · checklist ' + t.feitos + '/' + t.itens + ' (' + p + '%)' + (t.seg ? '<br>Tempo: ' + t.tempo : '');
      var href = t.id ? '/empresa/' + t.id : '';
      if (metrica === 'tempo') return { nome: t.nome, valor: t.seg, texto: t.tempo, dica: dicaTxt, cor: '#5b6fd6', href: href };
      return { nome: t.nome, valor: p, texto: t.feitos + '/' + t.itens + ' itens', dica: dicaTxt, cor: CORES[t.status], href: href };
    }).slice(0, 40);
  }

  // ---------- v1.16: colunas (uma ou várias séries por grupo) ----------
  function colunas(grupos, series, opc) {
    // grupos: [{rot, valores:[...], dicas:[...]}]; series: [{nome, cor}]
    opc = opc || {};
    var max = 0;
    grupos.forEach(function (g) { g.valores.forEach(function (v) { max = Math.max(max, v || 0); }); });
    if (!max) return '<p class="vazio">' + (opc.vazio || 'Sem dados ainda.') + '</p>';
    if (opc.max) max = opc.max;
    var W = 560, H = 190, base = 160, topo = 14, esq = 8, larg = (W - esq * 2) / grupos.length;
    var ns = series.length, lb = Math.min(38, (larg - 14) / ns);
    var svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="colunas" preserveAspectRatio="xMidYMid meet">';
    svg += '<line x1="0" x2="' + W + '" y1="' + base + '" y2="' + base + '" class="col-eixo"/>';
    grupos.forEach(function (g, gi) {
      var x0 = esq + gi * larg + (larg - lb * ns) / 2;
      g.valores.forEach(function (v, si) {
        var h = (v || 0) / max * (base - topo), x = x0 + si * lb, cor = series[si].cor;
        svg += '<rect class="col-barra" x="' + (x + 2) + '" width="' + (lb - 4) + '" y="' + base + '" height="0" data-y="' + (base - h) + '" data-h="' + h +
          '" fill="' + cor + '" style="transition-delay:' + (gi * 50 + si * 30) + 'ms" data-dica="' + esc(g.dicas ? g.dicas[si] : '') + '"/>';
        if (v) svg += '<text class="col-val" x="' + (x + lb / 2) + '" y="' + (base - h - 4) + '">' + esc(opc.fmt ? opc.fmt(v) : v) + '</text>';
      });
      svg += '<text class="col-rot" x="' + (esq + gi * larg + larg / 2) + '" y="' + (base + 18) + '"' + (g.atual ? ' font-weight="700"' : '') + '>' + esc(g.rot) + '</text>';
    });
    svg += '</svg>';
    var leg = series.length > 1 ? '<ul class="legenda linha">' + series.map(function (x) { return '<li><i style="background:' + x.cor + '"></i>' + esc(x.nome) + '</li>'; }).join('') + '</ul>' : '';
    return '<div class="bloco-colunas">' + (opc.titulo ? '<p class="rot-ed">' + opc.titulo + '</p>' : '') + svg + leg + '</div>';
  }

  function graficoPrincipal(escopo, metrica) {
    var hist = (escopo === 'geral' ? D.hist_geral : D.hist_meu) || [];
    var r = escopo === 'geral' ? D.geral : D.meu;
    var ult = hist.length - 1;
    if (metrica === 'concluidas') {
      return colunas(hist.map(function (h, i) {
        return { rot: h.rot, atual: i === ult, valores: [h.pct], dicas: ['<b>' + h.rot + '</b><br>' + h.concluidas + ' de ' + h.total + ' empresas concluídas (' + pct(h.pct) + '%)'] };
      }), [{ nome: 'Concluídas', cor: CORES.concluida }], { max: 100, fmt: function (v) { return pct(v) + '%'; }, titulo: 'Concluídas por competência <small>(% das empresas)</small>' });
    }
    if (metrica === 'nao_iniciadas') {
      return colunas(hist.map(function (h, i) {
        return { rot: h.rot, atual: i === ult, valores: [h.nao_iniciadas], dicas: ['<b>' + h.rot + '</b><br>' + h.nao_iniciadas + ' de ' + h.total + ' empresas não iniciadas'] };
      }), [{ nome: 'Não iniciadas', cor: CORES.pendente }], { titulo: 'Não iniciadas por competência', vazio: 'Nenhuma empresa sem iniciar nas últimas competências.' });
    }
    if (metrica === 'andamento') {
      var p = (escopo === 'geral' ? D.prog_geral : D.prog_meu) || [0, 0, 0, 0];
      var rots = ['até 25%', '25 a 50%', '50 a 75%', '75 a 100%'];
      return colunas(p.map(function (v, i) {
        return { rot: rots[i], valores: [v], dicas: ['<b>Checklist ' + rots[i] + ' feito</b><br>' + v + ' empresa' + (v === 1 ? '' : 's') + ' em andamento'] };
      }), [{ nome: 'Em andamento', cor: CORES.andamento }], { titulo: 'Empresas em andamento pelo quanto do checklist já foi feito', vazio: 'Nenhuma empresa em andamento agora.' });
    }
    if (metrica === 'tempo') {
      var ult3 = hist.slice(-3), cores = ['#c5cdf3', '#8d9ce6', '#4257c9'];
      var grupos = (D.faixas || []).map(function (f, fi) {
        return { rot: f, valores: ult3.map(function (h) { return h.faixas[fi]; }),
          dicas: ult3.map(function (h) { return '<b>' + h.rot + ' · ' + f + '</b><br>' + h.faixas[fi] + ' de ' + h.com_tempo + ' empresas concluídas'; }) };
      });
      var faixasHtml = colunas(grupos, ult3.map(function (h, i) { return { nome: h.rot + (i === ult3.length - 1 ? ' (atual)' : ''), cor: cores[3 - ult3.length + i] }; }),
        { titulo: 'Tempo de fechamento por faixa <small>(empresas concluídas, comparando com os meses anteriores)</small>', vazio: 'Ainda não há empresas concluídas com tempo registrado.' });
      var medias = colunas(hist.map(function (h, i) {
        return { rot: h.rot, atual: i === ult, valores: [Math.round(h.tempo_medio_seg / 60)], dicas: ['<b>' + h.rot + '</b><br>Tempo médio ' + (h.tempo_medio || '—') + ' · ' + h.com_tempo + ' empresas'] };
      }), [{ nome: 'Tempo médio', cor: '#5b6fd6' }], { titulo: 'Tempo médio por competência', fmt: function (v) { return dur(v * 60); } });
      return faixasHtml + medias;
    }
    return rosca(r);  // pendentes
  }

  function conteudo(escopo, metrica) {
    var r = escopo === 'geral' ? D.geral : D.meu;
    var h = '<div class="topo-painel"><h3>' + TITULOS[metrica] + (escopo === 'geral' ? ' · escritório' : ' · minhas empresas') +
      '</h3><button type="button" class="fechar" title="Fechar"><svg class="ic" aria-hidden="true"><use href="/static/icones.svg#fechar"/></svg></button></div><div class="graficos graficos-' + metrica + '">' +
      '<div class="bloco-principal">' + graficoPrincipal(escopo, metrica) + '</div>';
    if (escopo === 'geral' && D.equipe) {
      var lin = linhasEquipe(metrica);
      h += '<div class="bloco-barras"><p class="rot-ed">Por pessoa <small>(passe o mouse para detalhes, clique para ver as empresas)</small></p>' +
        barras(lin, metrica === 'pendentes' || metrica === 'concluidas' ? 100 : 0) + '</div>';
    } else {
      h += '<div class="bloco-barras"><p class="rot-ed">' + (metrica === 'tempo' ? 'Tempo por empresa' : 'Checklist de cada empresa') +
        ' <small>(passe o mouse para detalhes, clique para abrir a empresa)</small></p>' + barras(linhasMinhas(metrica), metrica === 'tempo' ? 0 : 100) + '</div>';
    }
    return h + '</div>';
  }

  function anima(painel) {
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        painel.querySelectorAll('.barras').forEach(function (bx) {  // todas as barras começam no mesmo ponto
          var larg = 0;
          bx.querySelectorAll('.rot-barra').forEach(function (r) { r.style.width = 'max-content'; larg = Math.max(larg, r.offsetWidth); r.style.width = ''; });
          bx.style.setProperty('--rot', Math.min(Math.max(larg + 4, 60), 260) + 'px');
        });
        painel.querySelectorAll('.enche').forEach(function (b) { b.style.width = b.style.getPropertyValue('--w'); });
        painel.querySelectorAll('.rosca-parte').forEach(function (c) { c.setAttribute('stroke-dasharray', c.getAttribute('data-final')); });
        painel.querySelectorAll('.col-barra').forEach(function (c) { c.setAttribute('y', c.getAttribute('data-y')); c.setAttribute('height', c.getAttribute('data-h')); });
      });
    });
  }

  function fecha(painel, depois) {
    var dentro = painel.querySelector('.painel-dentro');
    painel.style.height = painel.offsetHeight + 'px';
    painel.classList.remove('aberto');
    requestAnimationFrame(function () { painel.style.height = '0px'; });
    painel.querySelectorAll('.enche').forEach(function (b) { b.style.width = '0'; });
    setTimeout(function () {
      painel.hidden = true; painel.style.height = ''; dentro.innerHTML = '';
      painel.dataset.metrica = '';
      if (depois) depois();
    }, 300);
    document.querySelectorAll('.cards-interativos[data-escopo="' + painel.dataset.escopo + '"] .card').forEach(function (c) { c.classList.remove('selecionado'); });
  }

  function abre(painel, metrica, card) {
    var dentro = painel.querySelector('.painel-dentro');
    dentro.innerHTML = conteudo(painel.dataset.escopo, metrica);
    painel.dataset.metrica = metrica;
    painel.hidden = false;
    painel.style.height = '0px';
    var alvo = dentro.scrollHeight;
    requestAnimationFrame(function () {
      painel.classList.add('aberto');
      painel.style.height = alvo + 'px';
      setTimeout(function () { if (painel.dataset.metrica === metrica) painel.style.height = 'auto'; }, 320);
    });
    card.classList.add('selecionado');
    anima(painel);
    dentro.querySelector('.fechar').addEventListener('click', function () { fecha(painel); });
  }

  document.querySelectorAll('.cards-interativos').forEach(function (grupo) {
    var painel = document.querySelector('.painel-grafico[data-escopo="' + grupo.dataset.escopo + '"]');
    grupo.addEventListener('click', function (e) {
      var card = e.target.closest('.card');
      if (!card) return;
      var m = card.dataset.metrica, agora = Date.now();
      if (agora - (painel._ultimo || 0) < 450) return;  // clique duplo não abre e fecha na hora
      painel._ultimo = agora;
      if (!painel.hidden && painel.dataset.metrica === m) return fecha(painel);
      if (!painel.hidden) return fecha(painel, function () { abre(painel, m, card); });
      abre(painel, m, card);
    });
  });
  document.addEventListener('click', function (e) {
    var l = e.target.closest('.linha-barra[data-href]');
    if (l) window.location = l.dataset.href;
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('.painel-grafico').forEach(function (p) { if (!p.hidden) fecha(p); });
  });
})();
