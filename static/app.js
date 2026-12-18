// Seleção de linhas e ações em lote
(function () {
  function atualizaContagem() {
    var n = document.querySelectorAll('input.sel:checked').length;
    var el = document.getElementById('n-sel');
    if (el) el.textContent = n;
  }
  document.querySelectorAll('.sel-todos').forEach(function (t) {
    t.addEventListener('change', function () {
      (t.closest('form') || document).querySelectorAll('input.sel').forEach(function (c) { c.checked = t.checked; });
      atualizaContagem();
    });
  });
  document.addEventListener('change', function (e) {
    if (e.target.classList && e.target.classList.contains('sel')) atualizaContagem();
  });
  atualizaContagem();

  var acao = document.getElementById('acao-lote');
  function mostraOpcoes() {
    document.querySelectorAll('.lote .opc').forEach(function (o) {
      o.classList.toggle('vis', !!acao.value && o.classList.contains('opc-' + acao.value));
    });
  }
  if (acao) { acao.addEventListener('change', mostraOpcoes); mostraOpcoes(); }

  window.confirmaLote = function () {
    var n = document.querySelectorAll('input.sel:checked').length;
    if (!n) { alert('Selecione ao menos uma empresa.'); return false; }
    if (!acao || !acao.value) { alert('Escolha a ação em lote.'); return false; }
    var txt = acao.options[acao.selectedIndex].text;
    if (acao.value === 'apagar') {  // v1.16: apagar de vez pede para digitar APAGAR
      var r = prompt('Apagar de vez ' + n + ' empresa(s) inativa(s), com todas as competências, checklists e e-mails delas?\n' +
        'Antes é feita uma cópia do banco em backups_automaticos.\n\nDigite APAGAR para confirmar:');
      if (!r || r.trim().toUpperCase() !== 'APAGAR') return false;
      var f = acao.form, c = f.querySelector('input[name=confirma]');
      if (!c) { c = document.createElement('input'); c.type = 'hidden'; c.name = 'confirma'; f.appendChild(c); }
      c.value = 'APAGAR';
      return true;
    }
    return confirm('Aplicar "' + txt + '" em ' + n + ' empresa(s)?');
  };

  // Linhas clicáveis
  document.querySelectorAll('tr.clicavel').forEach(function (tr) {
    tr.addEventListener('click', function (e) { if (e.target.tagName !== 'A') location.href = tr.dataset.href; });
  });

  // Checklist: salva sozinho cada item ao marcar / ao sair do campo de observação
  var formCk = document.getElementById('form-checklist');
  if (formCk && formCk.dataset.marcar) {
    var aviso = document.getElementById('salvando');
    var fila = Promise.resolve();
    function salvar(tr) {
      var id = tr.dataset.item;
      var marcado = tr.querySelector('input[type=radio]:checked');
      var obs = tr.querySelector('input.obs');
      var dados = new FormData();
      dados.append('_csrf', formCk.querySelector('input[name=_csrf]').value);
      dados.append('item_id', id);
      dados.append('status', marcado ? marcado.value : 'pendente');
      dados.append('obs', obs ? obs.value : '');
      if (aviso) { aviso.textContent = 'Salvando…'; aviso.className = 'salvando'; }
      fila = fila.then(function () {
        return fetch(formCk.dataset.marcar, { method: 'POST', body: dados, credentials: 'same-origin' })
          .then(function (r) { return r.json(); })
          .then(function (j) {
            if (!j.ok) throw new Error(j.erro || 'Erro ao salvar');
            tr.className = 'item ' + (marcado ? marcado.value : 'pendente');
            var ult = tr.querySelector('td.ultima');
            if (ult) { ult.innerHTML = '<small></small>'; var sm = ult.firstChild; sm.appendChild(document.createTextNode(j.usuario || '')); sm.appendChild(document.createElement('br')); sm.appendChild(document.createTextNode(j.quando || '')); }
            var prog = document.getElementById('progresso');
            if (prog) prog.textContent = j.feitos + '/' + j.n_itens;
            if (aviso) { aviso.textContent = 'Salvo'; aviso.className = 'salvando ok'; }
            if (j.iniciou) location.reload();
          })
          .catch(function (e) {
            if (aviso) { aviso.textContent = 'Não salvou: ' + e.message; aviso.className = 'salvando erro'; }
            alert('Não foi possível salvar: ' + e.message);
          });
      });
    }
    formCk.addEventListener('change', function (e) {
      var tr = e.target.closest('tr.item');
      if (tr && (e.target.type === 'radio' || e.target.classList.contains('obs'))) salvar(tr);
    });
  }

  // Editar o texto de um item do checklist da empresa
  window.editarItem = function (id, btn) {
    var tr = btn.closest('tr');
    var atual = tr.querySelector('.desc').textContent;
    var novo = prompt('Novo texto do item (vale desta competência em diante):', atual);
    if (novo === null) return;
    novo = novo.trim();
    if (!novo || novo === atual) return;
    var f = document.getElementById('form-editar');
    f.querySelector('input[name=item_id]').value = id;
    f.querySelector('input[name=descricao]').value = novo;
    f.submit();
  };

  // Link do item (site ou pasta do PC)
  window.linkItem = function (id, link, texto) {
    var novo = prompt('Link do item: endereço do site (ex.: www.sefaz.rs.gov.br) ou pasta do PC (ex.: C:\\Empresa\\Guias).\nDeixe vazio para tirar o link.', link || '');
    if (novo === null) return;
    var txt = novo.trim() ? prompt('Texto que aparece no link (ex.: Portal SEFAZ):', texto || '') : '';
    if (txt === null) return;
    var f = document.getElementById('form-editar');
    f.querySelector('input[name=item_id]').value = id;
    f.querySelector('input[name=descricao]').value = '';
    ['link', 'link_texto'].forEach(function (n, i) {
      var c = f.querySelector('input[name=' + n + ']');
      c.disabled = false; c.value = i ? txt.trim() : novo.trim();
    });
    f.submit();
  };
  function copiaTexto(t) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t);
    var a = document.createElement('textarea');
    a.value = t; a.style.position = 'fixed'; a.style.opacity = '0';
    document.body.appendChild(a); a.select();
    try { document.execCommand('copy'); } finally { document.body.removeChild(a); }
    return Promise.resolve();
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest('.link-pasta');
    if (!b) return;
    copiaTexto(b.dataset.caminho).then(function () {
      var dica = document.createElement('span');
      dica.className = 'dica-copiado';
      dica.textContent = 'Caminho copiado! Abra o Explorador (Win+E), clique na barra de endereço e cole (Ctrl+V).';
      b.after(dica);
      setTimeout(function () { dica.remove(); }, 4500);
    });
  });

  // Filtro de lista com checkboxes (tela do usuário)
  var filtro = document.getElementById('filtro-lista');
  if (filtro) {
    filtro.addEventListener('input', function () {
      var q = filtro.value.toLowerCase();
      document.querySelectorAll('.linha-filtro').forEach(function (l) {
        l.style.display = l.textContent.toLowerCase().indexOf(q) >= 0 ? '' : 'none';
      });
    });
  }
  window.marcarVisiveis = function (v) {
    document.querySelectorAll('.linha-filtro').forEach(function (l) {
      if (l.style.display !== 'none') l.querySelector('input').checked = v;
    });
    atualizaContagem();
  };

  // Balão do Simples Nacional: salva faturamento/RBT12 ao sair do campo e recalcula
  var balao = document.getElementById('balao-simples');
  if (balao) {
    var st = document.getElementById('balao-status'), filaB = Promise.resolve();
    balao.addEventListener('change', function (e) {
      var inp = e.target;
      if (!inp.classList.contains('fat')) return;
      var dados = new FormData();
      dados.append('_csrf', balao.dataset.csrf);
      dados.append('campo', inp.dataset.campo);
      dados.append('valor', inp.value);
      st.textContent = 'Salvando…'; st.className = 'salvando';
      filaB = filaB.then(function () {
        return fetch(balao.dataset.url, { method: 'POST', body: dados, credentials: 'same-origin' })
          .then(function (r) { return r.json(); })
          .then(function (j) {
            if (!j.ok) { st.textContent = j.erro || 'Erro ao salvar'; st.className = 'salvando erro'; return; }
            document.getElementById('simples-resultado').innerHTML = j.html;
            st.textContent = 'Salvo'; st.className = 'salvando ok';
          })
          .catch(function () { st.textContent = 'Sem conexão com o servidor. Tente de novo.'; st.className = 'salvando erro'; });
      });
    });
    balao.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && e.target.classList.contains('fat')) { e.preventDefault(); e.target.blur(); }
    });
  }

  // Editor de texto formatado (e-mails, assinatura e mensagens prontas)
  document.querySelectorAll('.editor').forEach(function (ed) {
    var area = ed.querySelector('.ed-area'), campo = ed.querySelector('textarea'), faixa = null;
    function guarda() {
      var sel = window.getSelection();
      if (sel.rangeCount && area.contains(sel.anchorNode)) faixa = sel.getRangeAt(0).cloneRange();
    }
    function volta() {
      area.focus();
      if (faixa) { var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(faixa); }
    }
    function cmd(c, v) {
      volta();
      document.execCommand('styleWithCSS', false, c === 'foreColor' || c === 'hiliteColor');
      if (c === 'formatBlock' && v) v = '<' + v + '>';
      document.execCommand(c, false, v === undefined ? null : v);
      guarda();
    }
    function insere(html) { volta(); document.execCommand('insertHTML', false, html); guarda(); mostraVarsEnvio(); }
    // v1.16: {cumprimento}, {data_envio} e {hora_envio} ficam como texto no editor, iguais às outras
    // variáveis; são trocadas na hora do envio. Textos antigos com a caixinha voltam a ser variável.
    function mostraVarsEnvio() {
      area.querySelectorAll('.var-envio').forEach(function (s) { s.replaceWith('{' + s.dataset.var + '}'); });
    }
    function htmlParaSalvar() {
      var c = area.cloneNode(true);
      c.querySelectorAll('.var-envio').forEach(function (s) { s.replaceWith('{' + s.dataset.var + '}'); });
      return c.innerHTML;
    }
    mostraVarsEnvio();
    area.addEventListener('focus', function () { document.execCommand('defaultParagraphSeparator', false, 'div'); });
    area.addEventListener('keyup', guarda); area.addEventListener('mouseup', guarda); area.addEventListener('input', guarda);
    ed.querySelectorAll('.ed-barra button[data-cmd]').forEach(function (b) {
      b.addEventListener('mousedown', function (e) { e.preventDefault(); });
      b.addEventListener('click', function () {
        var c = b.dataset.cmd, v;
        if (c === 'createLink') { v = prompt('Endereço do link (https://...)', 'https://'); if (!v) return; }
        if (c === 'insertImage') { v = prompt('Endereço da imagem (https://...)', 'https://'); if (!v) return; }
        cmd(c, v);
      });
    });
    ed.querySelectorAll('.ed-barra select[data-cmd], .ed-barra input[data-cmd]').forEach(function (s) {
      s.addEventListener('change', function () {
        if (!s.value) return;
        cmd(s.dataset.cmd, s.value);
        if (s.tagName === 'SELECT') s.value = '';
      });
    });
    var msg = ed.querySelector('.ed-msg');
    if (msg) msg.addEventListener('change', function () {
      var t = document.getElementById('msg-' + msg.value), op = msg.selectedOptions[0], f = ed.closest('form');
      if (t) insere(t.innerHTML);
      if (f && op) {
        if (op.dataset.assunto && f.assunto) f.assunto.value = op.dataset.assunto;
        ['para', 'cc', 'cco'].forEach(function (k) {
          if (!op.dataset[k] || !f[k]) return;
          var atuais = f[k].value.split(/[;,\s]+/).filter(Boolean);
          op.dataset[k].split(/[;,\s]+/).filter(Boolean).forEach(function (e) {
            if (atuais.map(function (x) { return x.toLowerCase(); }).indexOf(e.toLowerCase()) < 0) atuais.push(e);
          });
          f[k].value = atuais.join('; ');
        });
        if (op.dataset.anexos) {
          var h = document.createElement('input');
          h.type = 'hidden'; h.name = 'anexos_msg'; h.value = msg.value; f.appendChild(h);
          var aviso = f.querySelector('.aviso-anexos-msg');
          if (aviso) aviso.hidden = false;
        }
      }
      msg.value = '';
    });
    var vsel = ed.querySelector('.ed-var');  // v1.13: seletor de variáveis
    if (vsel) vsel.addEventListener('change', function () {
      if (vsel.value) insere('{' + vsel.value + '}');
      vsel.value = '';
    });
    var ass = ed.querySelector('.ed-assinatura');
    if (ass) {
      ass.addEventListener('mousedown', function (e) { e.preventDefault(); });
      ass.addEventListener('click', function () { insere(ed.querySelector('.tpl-assinatura').innerHTML); });
    }
    // Linhas condicionais: <div class="cond" data-cond="NOME"> (aparece destacado com a etiqueta)
    function condDe(n) {
      while (n && n !== area) { if (n.nodeType === 1 && n.classList && n.classList.contains('cond')) return n; n = n.parentNode; }
      return null;
    }
    function condAtual() {
      var sel = window.getSelection();
      return sel.rangeCount ? condDe(sel.anchorNode) : null;
    }
    function linhaDe(n, pai) {  // filho direto de `pai` que contém o nó n
      while (n && n.parentNode !== pai) n = n.parentNode;
      return n;
    }
    function nomesExistentes() {
      var vistos = [];
      document.querySelectorAll('.ed-area .cond').forEach(function (c) {
        if (vistos.indexOf(c.dataset.cond) < 0) vistos.push(c.dataset.cond);
      });
      return vistos;
    }
    // Seletor do nome: impostos das configurações + nomes já usados + nome livre
    function escolheNome(atual, pronto) {
      var impostos = [];
      try { impostos = JSON.parse(ed.dataset.obrigacoes || '[]'); } catch (e) { impostos = []; }
      var usados = nomesExistentes().filter(function (n) { return impostos.indexOf(n) < 0; });
      var d = document.createElement('dialog');
      d.className = 'janela janela-cond';
      var h = '<h2>Condição <button type="button" class="fechar" data-x><svg class="ic" aria-hidden="true"><use href="/static/icones.svg#fechar"/></svg></button></h2>' +
        '<p><small>Esta parte só entra no e-mail quando o imposto estiver no e-mail (item ligado no checklist marcado como Feito).</small></p>';
      if (impostos.length) {
        h += '<p class="rot-ed">Impostos das configurações</p><div class="chips">' + impostos.map(function (n) {
          return '<button type="button" class="chip" data-n="' + n.replace(/"/g, '&quot;') + '">' + n.replace(/</g, '&lt;') + '</button>';
        }).join('') + '</div>';
      }
      if (usados.length) {
        h += '<p class="rot-ed">Já usadas neste texto</p><div class="chips">' + usados.map(function (n) {
          return '<button type="button" class="chip" data-n="' + n.replace(/"/g, '&quot;') + '">' + n.replace(/</g, '&lt;') + '</button>';
        }).join('') + '</div>';
      }
      h += '<form class="form-linha" method="dialog"><label style="flex:1">Outro nome<input name="n" placeholder="Ex.: Retenções"></label>' +
        '<button class="btn primario">OK</button></form>';
      d.innerHTML = h;
      document.body.appendChild(d);
      var campo = d.querySelector('input[name=n]');
      campo.value = atual || '';
      d.querySelectorAll('.chip').forEach(function (c) {
        if (c.dataset.n === atual) c.classList.add('ativo');
      });
      function fim(nome) {
        d.classList.add('saindo');
        setTimeout(function () { d.close(); d.remove(); area.focus(); volta(); if (nome) pronto(nome.trim()); }, 160);
      }
      d.addEventListener('click', function (e) {
        var c = e.target.closest('.chip');
        if (c) return fim(c.dataset.n);
        if (e.target.hasAttribute('data-x') || e.target === d) fim(null);
      });
      d.querySelector('form').addEventListener('submit', function (e) { e.preventDefault(); fim(campo.value); });
      d.addEventListener('cancel', function (e) { e.preventDefault(); fim(null); });
      d.showModal();
      (d.querySelector('.chip') || campo).focus();
    }
    function soltaTextoEmLinhas(pai) {  // texto solto vira <div> para dar para pegar linhas inteiras
      var soltos = [], blocos = /^(DIV|P|UL|OL|H1|H2|H3|BLOCKQUOTE|TABLE)$/;
      function embrulha(lista) {
        if (lista.length === 1 && lista[0].nodeName === 'BR') { lista[0].remove(); return; }
        var d = document.createElement('div');
        pai.insertBefore(d, lista[0]);
        lista.forEach(function (n) { if (n.nodeName !== 'BR' || n !== lista[lista.length - 1]) d.appendChild(n); else n.remove(); });
        if (!d.childNodes.length) d.appendChild(document.createElement('br'));
      }
      Array.prototype.slice.call(pai.childNodes).forEach(function (n) {
        if (n.nodeType === 3 && !n.textContent.trim() && !soltos.length) return;
        if (n.nodeType === 3 || (n.nodeType === 1 && !blocos.test(n.tagName))) {
          soltos.push(n);
          if (n.nodeName === 'BR') { embrulha(soltos); soltos = []; }
        } else if (soltos.length) { embrulha(soltos); soltos = []; }
      });
      if (soltos.length) embrulha(soltos);
    }
    function linhasSelecionadas(pai) {
      var sel = window.getSelection();
      if (!sel.rangeCount) return [];
      var r = sel.getRangeAt(0);
      var l = Array.prototype.slice.call(pai.children).filter(function (c) { return r.intersectsNode(c); });
      if (!l.length) { var x = linhaDe(r.startContainer, pai); if (x && x.nodeType === 1) l = [x]; }
      return l;
    }
    function garanteLinhaDepois(box) {  // sempre há uma linha normal depois do trecho, para sair dele
      if (!box.nextElementSibling && box.parentNode === area) {
        var d = document.createElement('div');
        d.appendChild(document.createElement('br'));
        area.appendChild(d);
      }
    }
    function criaCond() {
      volta();
      var dentro = condAtual(), pai = dentro || area;
      soltaTextoEmLinhas(pai);
      var linhas = linhasSelecionadas(pai);
      if (!linhas.length) { alert('Selecione as linhas que devem ficar condicionais.'); return; }
      escolheNome('', function (nome) {
        if (!nome) return;
        var box = document.createElement('div');
        box.className = 'cond'; box.dataset.cond = nome;
        pai.insertBefore(box, linhas[0]);
        linhas.forEach(function (l) { box.appendChild(l); });
        garanteLinhaDepois(box);
        guarda();
      });
    }
    function removeCond() {  // tira só as linhas selecionadas do trecho; o resto continua condicional
      volta();
      var c = condAtual();
      if (!c) { alert('Clique na linha (ou selecione as linhas) que deve deixar de ser condicional.'); return; }
      var linhas = linhasSelecionadas(c);
      if (!linhas.length) return;
      var todas = Array.prototype.slice.call(c.children);
      var ini = todas.indexOf(linhas[0]), fim = todas.indexOf(linhas[linhas.length - 1]);
      var depois = todas.slice(fim + 1);
      var ref = c.nextSibling;
      linhas.forEach(function (l) { c.parentNode.insertBefore(l, ref); });
      if (depois.length) {
        var b = document.createElement('div');
        b.className = 'cond'; b.dataset.cond = c.dataset.cond;
        depois.forEach(function (l) { b.appendChild(l); });
        c.parentNode.insertBefore(b, ref);
      }
      if (ini === 0) c.remove();
      guarda();
    }
    // Enter numa linha vazia no fim do trecho condicional: sai do trecho (como numa lista)
    area.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' || e.shiftKey) return;
      var c = condAtual();
      if (!c) return;
      var l = linhaDe(window.getSelection().anchorNode, c);
      if (!l || l !== c.lastElementChild || l.textContent.trim()) return;
      e.preventDefault();
      c.parentNode.insertBefore(l, c.nextSibling);
      if (!c.children.length) c.remove();
      var r = document.createRange(); r.setStart(l, 0); r.collapse(true);
      var s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
    });
    ed.querySelectorAll('.ed-cond').forEach(function (b) {
      b.addEventListener('mousedown', function (e) { e.preventDefault(); });
      b.addEventListener('click', function () {
        if (b.dataset.acao === 'criar') return criaCond();
        if (b.dataset.acao === 'remover') return removeCond();
        volta();
        var c = condAtual();
        if (!c) { alert('Clique dentro de um trecho condicional primeiro.'); return; }
        escolheNome(c.dataset.cond, function (n) { if (n) c.dataset.cond = n; });
      });
    });
    var form = ed.closest('form');
    if (form) form.addEventListener('submit', function () { campo.value = htmlParaSalvar(); });
  });
})();

// Janelas (v1.9): abrem e fecham com animação
window.abreJanela = function (id) {
  var d = document.getElementById(id);
  if (!d) return;
  d.classList.remove('saindo');
  d.showModal();
  var f = d.querySelector('input:not([type=hidden]), textarea');
  if (f) f.focus();
};
window.fechaJanela = function (el) {
  var d = el.closest ? el.closest('dialog') : el;
  d.classList.add('saindo');
  setTimeout(function () { d.close(); d.classList.remove('saindo'); }, 180);
};
document.addEventListener('click', function (e) {
  if (e.target.tagName === 'DIALOG' && e.target.classList.contains('janela')) fechaJanela(e.target);
});

// Competência digitada: 112026 vira 11/2026 enquanto digita
(function () {
  var c = document.querySelector('.comp-digitada');
  if (!c) return;
  c.addEventListener('focus', function () { c.select(); });
  c.addEventListener('input', function () {
    var d = c.value.replace(/\D/g, '');
    if (d.length > 2 && c.value.indexOf('/') < 0) c.value = d.slice(0, 2) + '/' + d.slice(2, 6);
  });
})();

// Tabela de controle do início (v1.10): WhatsApp, observação, "sem e-mail" e ordem arrastando
(function () {
  var tab = document.getElementById('tab-controle');
  if (!tab) return;
  var csrf = document.getElementById('csrf-controle').value;
  function salva(tr, campo, valor, depois) {
    var f = new FormData();
    f.append('_csrf', csrf); f.append('campo', campo); f.append('valor', valor);
    tr.classList.add('salvando-linha');
    fetch(tr.dataset.controle, { method: 'POST', body: f, credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function () { tr.classList.remove('salvando-linha'); tr.classList.add('salvo-linha');
        setTimeout(function () { tr.classList.remove('salvo-linha'); }, 900); if (depois) depois(); })
      .catch(function () { tr.classList.remove('salvando-linha'); alert('Não foi possível salvar. Recarregue a página.'); });
  }
  tab.addEventListener('change', function (e) {
    var tr = e.target.closest('tr');
    if (e.target.classList.contains('whats')) salva(tr, 'whats', e.target.checked ? '1' : '0');
    if (e.target.hasAttribute('data-sem-email')) salva(tr, 'sem_email', '1', function () { location.reload(); });
  });
  tab.addEventListener('click', function (e) {
    var tr = e.target.closest('tr[data-href]');
    if (tr && !tab.classList.contains('modo-arrastar') && !e.target.closest('input,button,a,label,select,textarea')) {
      location.href = tr.dataset.href; return;
    }
    var b = e.target.closest('button[data-sem-email]');
    if (b) salva(b.closest('tr'), 'sem_email', '0', function () { location.reload(); });
  });
  tab.querySelectorAll('.obs-controle').forEach(function (o) {
    o.dataset.antes = o.value;
    o.addEventListener('blur', function () {
      if (o.value === o.dataset.antes && !o.classList.contains('herdada')) return;
      if (o.value === o.dataset.antes && o.classList.contains('herdada')) return;
      o.dataset.antes = o.value; o.classList.remove('herdada');
      salva(o.closest('tr'), 'obs', o.value);
    });
    o.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); o.blur(); } });
  });

  // ordem arrastando
  var corpo = tab.tBodies[0], arrastando = null;
  var botao = document.getElementById('btn-arrastar');
  if (botao) botao.addEventListener('click', function () {
    var ligado = tab.classList.toggle('modo-arrastar');
    botao.classList.toggle('primario', ligado);
    botao.innerHTML = ligado ? '<svg class="ic" aria-hidden="true"><use href="/static/icones.svg#ok"/></svg> Pronto (agora salve a ordem)' : '<svg class="ic" aria-hidden="true"><use href="/static/icones.svg#ordem"/></svg> Organizar arrastando';
    corpo.querySelectorAll('tr[data-empresa]').forEach(function (tr) { tr.draggable = ligado; });
  });
  corpo.addEventListener('dragstart', function (e) {
    arrastando = e.target.closest('tr'); arrastando.classList.add('arrastando');
    e.dataTransfer.effectAllowed = 'move';
  });
  corpo.addEventListener('dragend', function () { if (arrastando) arrastando.classList.remove('arrastando'); arrastando = null; });
  corpo.addEventListener('dragover', function (e) {
    if (!arrastando) return;
    e.preventDefault();
    var alvo = e.target.closest('tr');
    if (!alvo || alvo === arrastando) return;
    var r = alvo.getBoundingClientRect();
    corpo.insertBefore(arrastando, e.clientY > r.top + r.height / 2 ? alvo.nextSibling : alvo);
  });
  var fo = document.getElementById('form-ordem');
  if (fo) fo.addEventListener('submit', function (e) {
    var b = e.submitter;
    var ids = Array.prototype.map.call(corpo.querySelectorAll('tr[data-empresa]'), function (tr) { return tr.dataset.empresa; });
    fo.empresas.value = ids.join(',');
    if (b && b.dataset.novo) {
      var n = prompt('Nome desta ordem (ex.: Prioridade da semana):', '');
      if (!n || !n.trim()) { e.preventDefault(); return; }
      fo.nome.value = n.trim(); fo.id.value = '';
    } else if (b && b.dataset.renomear) {
      var r = prompt('Novo nome da ordem:', fo.nome.value);
      if (!r || !r.trim()) { e.preventDefault(); return; }
      fo.nome.value = r.trim();
    }
  });
})();


// v1.13: e-mail condicional no Cc/Cco ("exemplo@email.com [DIFAL]")
window.icone = function (n) {
  return '<svg class="ic" aria-hidden="true"><use href="/static/icones.svg#' + n + '"/></svg>';
};
(function () {
  function escolheImposto(lista, atual, pronto) {
    var d = document.createElement('dialog');
    d.className = 'janela janela-cond';
    function esc(t) { return String(t).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;'); }
    d.innerHTML = '<h2>Só enviar para este e-mail se tiver… <button type="button" class="fechar" data-x>' + icone('fechar') + '</button></h2>' +
      (lista.length ? '<div class="chips">' + lista.map(function (n) {
        return '<button type="button" class="chip' + (n === atual ? ' ativo' : '') + '" data-n="' + esc(n) + '">' + esc(n) + '</button>';
      }).join('') + '</div>' : '') +
      '<form class="form-linha" method="dialog"><label style="flex:1">Outro nome<input name="n" placeholder="Ex.: Retenções"></label>' +
      '<button class="btn primario">OK</button></form>';
    document.body.appendChild(d);
    var campo = d.querySelector('input[name=n]');
    campo.value = atual || '';
    function fim(nome) { d.close(); d.remove(); if (nome && nome.trim()) pronto(nome.trim().replace(/[\[\]]/g, '')); }
    d.addEventListener('click', function (e) {
      var c = e.target.closest('.chip');
      if (c) return fim(c.dataset.n);
      if (e.target.closest('[data-x]') || e.target === d) fim(null);
    });
    d.querySelector('form').addEventListener('submit', function (e) { e.preventDefault(); fim(campo.value); });
    d.addEventListener('cancel', function (e) { e.preventDefault(); fim(null); });
    d.showModal();
  }
  document.querySelectorAll('.campo-cond').forEach(function (box) {
    var inp = box.querySelector('input'), sel = [0, 0];
    // guarda a seleção/cursor sempre que muda (o clique no botão não pode perdê-la)
    ['keyup', 'mouseup', 'select', 'input'].forEach(function (ev) {
      inp.addEventListener(ev, function () { sel = [inp.selectionStart || 0, inp.selectionEnd || 0]; });
    });
    document.addEventListener('selectionchange', function () {
      if (document.activeElement === inp) sel = [inp.selectionStart || 0, inp.selectionEnd || 0];
    });
    // endereços tocados pelo cursor ou pela seleção (aceita selecionar com espaço/; antes ou depois, e vários)
    function enderecosMarcados() {
      var re = /([^\s;,\[\]]+)(\s*\[([^\]]*)\])?/g, m, out = [], ini = sel[0], fim = sel[1];
      while ((m = re.exec(inp.value))) {
        var a = m.index, b = m.index + m[0].length;
        var toca = ini === fim ? (ini >= a && ini <= b) : (a < fim && b > ini);
        if (toca && m[1].indexOf('@') > 0) out.push({ ini: a, fim: b, email: m[1], cond: m[3] || '' });
      }
      if (!out.length && ini === fim) {  // cursor no espaço entre dois endereços: pega o seguinte
        re.lastIndex = 0;
        while ((m = re.exec(inp.value))) {
          if (m.index >= ini && m[1].indexOf('@') > 0) { out.push({ ini: m.index, fim: m.index + m[0].length, email: m[1], cond: m[3] || '' }); break; }
        }
      }
      return out;
    }
    function aplica(lista, fn) {  // do fim para o começo, para as posições não mudarem
      var v = inp.value;
      lista.slice().reverse().forEach(function (x) { v = v.slice(0, x.ini) + fn(x) + v.slice(x.fim); });
      inp.value = v; inp.focus();
      sel = [v.length, v.length];
    }
    box.querySelectorAll('button[data-cc]').forEach(function (b) {
      b.addEventListener('mousedown', function (e) { e.preventDefault(); });
      b.addEventListener('click', function () {
        var lista = enderecosMarcados();
        if (!lista.length) {
          alert('Selecione com o mouse (ou clique dentro de) o endereço de e-mail, ex.: exemplo@email.com, e clique de novo.');
          return;
        }
        if (b.dataset.cc === 'remover') { aplica(lista, function (x) { return x.email; }); return; }
        var impostos = [];
        try { impostos = JSON.parse(box.dataset.obrigacoes || '[]'); } catch (e) { impostos = []; }
        escolheImposto(impostos, lista[0].cond, function (nome) {
          aplica(lista, function (x) { return x.email + ' [' + nome + ']'; });
        });
      });
    });
  });
})();

// v1.13: atualização automática (pedidos, rascunhos e mudanças feitas por outras pessoas)
(function () {
  var b = document.body, url = b.dataset.urlAtualiza;
  if (!url) return;
  var tela = b.dataset.atualiza, emp = b.dataset.empresa, ultima = null, mexeu = false, aviso = null;
  var bp = document.getElementById('badge-pedidos'), br = document.getElementById('badge-rascunhos');
  var pedidosAntes = bp ? parseInt(bp.textContent || '0', 10) || 0 : 0;
  document.addEventListener('input', function () { mexeu = true; });
  function ocupado() {
    var a = document.activeElement;
    return mexeu || document.querySelector('dialog[open]') ||
      (a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && a.type !== 'checkbox' && a.type !== 'radio'));
  }
  function avisa(txt, recarregar) {
    if (aviso) aviso.remove();
    aviso = document.createElement('div');
    aviso.className = 'toast';
    aviso.innerHTML = icone('aviso') + ' ';
    aviso.appendChild(document.createTextNode(txt));
    if (recarregar) {
      var bt = document.createElement('button');
      bt.className = 'btn mini'; bt.textContent = 'Atualizar';
      bt.onclick = function () { location.reload(); };
      aviso.appendChild(bt);
    }
    var x = document.createElement('button');
    x.className = 'fechar'; x.innerHTML = icone('fechar'); x.title = 'Fechar';
    x.onclick = function () { aviso.remove(); aviso = null; };
    aviso.appendChild(x);
    document.body.appendChild(aviso);
  }
  function badge(el, n) { if (el) { el.textContent = n; el.hidden = !n; } }
  function consulta() {
    if (document.hidden) return;
    fetch(url + (emp ? '?empresa=' + encodeURIComponent(emp) : ''), { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (j) {
        badge(bp, j.pedidos); badge(br, j.rascunhos);
        if (j.pedidos > pedidosAntes) avisa('Chegou pedido novo. Veja em Pedidos.', false);
        pedidosAntes = j.pedidos;
        if (ultima === null) { ultima = j.mudanca; return; }
        if (j.mudanca !== ultima) {
          ultima = j.mudanca;
          if (!tela) return;
          if (ocupado()) avisa('Outra pessoa fez mudanças nesta tela.', true);
          else location.reload();
        }
      })
      .catch(function () { /* servidor fora do ar: tenta de novo na próxima */ });
  }
  consulta();
  setInterval(consulta, 15000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) consulta(); });
})();

// v1.14: janela "Servidor de envio" (abrir, fechar e testar a conexão sem salvar)
(function () {
  document.querySelectorAll('[data-abre]').forEach(function (b) {
    b.addEventListener('click', function () { var d = document.getElementById(b.dataset.abre); if (d) d.showModal(); });
  });
  document.querySelectorAll('dialog [data-fecha]').forEach(function (b) {
    b.addEventListener('click', function () { b.closest('dialog').close(); });
  });
  document.querySelectorAll('[data-testar]').forEach(function (b) {
    b.addEventListener('click', function () {
      var f = b.closest('form'), out = f.querySelector('.resultado-teste'), fd = new FormData(f);
      fd.set('acao', 'testar');
      out.hidden = false; out.className = 'resultado-teste'; out.textContent = 'Testando…';
      b.disabled = true;
      fetch(b.dataset.testar, { method: 'POST', body: fd, credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (j) { out.textContent = j.msg; out.className = 'resultado-teste ' + (j.ok ? 'guia-ok' : 'guia-erro'); })
        .catch(function () { out.textContent = 'Não foi possível testar agora.'; out.className = 'resultado-teste guia-erro'; })
        .then(function () { b.disabled = false; });
    });
  });
})();

// v1.14: e-mails já usados na empresa aparecem ao clicar no "Para"
(function () {
  document.querySelectorAll('input[data-sugestoes]').forEach(function (inp) {
    var lista = [];
    try { lista = JSON.parse(inp.dataset.sugestoes || '[]'); } catch (e) { lista = []; }
    if (!lista.length) return;
    var box = document.createElement('div');
    box.className = 'sugestoes'; box.hidden = true;
    inp.insertAdjacentElement('afterend', box);
    function atuais() { return inp.value.split(/[;,\s]+/).filter(Boolean).map(function (s) { return s.toLowerCase(); }); }
    function mostra() {
      var a = atuais();
      box.innerHTML = '';
      lista.forEach(function (e) {
        if (a.indexOf(e.toLowerCase()) >= 0) return;
        var b = document.createElement('button');
        b.type = 'button'; b.className = 'chip'; b.textContent = e;
        b.addEventListener('mousedown', function (ev) { ev.preventDefault(); });
        b.addEventListener('click', function (ev) {
          ev.preventDefault();
          var v = inp.value.replace(/[;,\s]+$/, '');
          inp.value = v ? v + '; ' + e : e;
          inp.focus(); mostra();
        });
        box.appendChild(b);
      });
      if (!box.children.length) { box.hidden = true; return; }
      var t = document.createElement('small');
      t.textContent = 'Já usados nesta empresa:';
      box.insertBefore(t, box.firstChild);
      box.hidden = false;
    }
    inp.addEventListener('focus', mostra);
    inp.addEventListener('click', mostra);
    inp.addEventListener('input', mostra);
    inp.addEventListener('blur', function () { setTimeout(function () { if (document.activeElement !== inp) box.hidden = true; }, 150); });
  });
})();

// v1.14: ao enviar, confirma se falta assunto, texto ou assinatura (sem destinatário não envia)
(function () {
  var f = document.getElementById('form-email');
  if (!f) return;
  var b = f.querySelector('button[name=acao][value=enviar]');
  if (!b) return;
  b.addEventListener('click', function (ev) {
    if (!f.para.value.trim()) {
      ev.preventDefault();
      alert('Informe o destinatário (Para) antes de enviar.');
      f.para.focus();
      return;
    }
    var falta = [], area = f.querySelector('.ed-area');
    if (!f.assunto.value.trim()) falta.push('assunto');
    if (area) {
      var c = area.cloneNode(true), temAss = !!c.querySelector('.assinatura');
      c.querySelectorAll('.assinatura').forEach(function (x) { x.remove(); });
      if (!c.textContent.replace(/\u00a0/g, ' ').trim() && !c.querySelector('img')) falta.push('texto da mensagem');
      if (!temAss) falta.push('assinatura');
    }
    var txt = falta.length ? 'Este e-mail está sem: ' + falta.join(', ') + '.\n\nEnviar mesmo assim?' : 'Enviar este e-mail agora?';
    if (!confirm(txt)) ev.preventDefault();
  });
})();


// v1.15: qualquer lista ordena clicando no título da coluna (A→Z, Z→A, volta à ordem original)
(function () {
  function valorCelula(td) {
    if (!td) return '';
    var c = td.querySelector('select, input:not([type=hidden]), textarea');
    if (c) return c.type === 'checkbox' ? (c.checked ? '1' : '0') : (c.value || '');
    return td.textContent.replace(/\s+/g, ' ').trim();
  }
  function chave(txt) {
    var t = (txt || '').trim(), m;
    if (!t || t === '—' || t === '-') return null;
    if ((m = t.match(/^(\d{2})\/(\d{2})\/(\d{4})(?:\D+(\d{2}):(\d{2}))?/)))
      return +(m[3] + m[2] + m[1] + (m[4] || '00') + (m[5] || '00'));
    if ((m = t.match(/^(\d{2})\/(\d{4})$/))) return +(m[2] + m[1]);
    if ((m = t.match(/^(?:(\d+)d\s*)?(?:(\d+)h\s*)?(\d+)min$/)))
      return (+(m[1] || 0)) * 1440 + (+(m[2] || 0)) * 60 + (+m[3]);
    if (/^-?(R\$\s*)?\d{1,3}(\.\d{3})*(,\d+)?\s*%?$/.test(t) || /^-?\d+(,\d+)?\s*%?$/.test(t))
      return parseFloat(t.replace(/R\$|\s|%|\./g, '').replace(',', '.'));
    return t;
  }
  function compara(a, b) {
    if (a === null && b === null) return 0;
    if (a === null) return 1;
    if (b === null) return -1;
    if (typeof a === 'number' && typeof b === 'number') return a - b;
    return String(a).localeCompare(String(b), 'pt-BR', { numeric: true, sensitivity: 'base' });
  }
  document.querySelectorAll('table.tabela').forEach(function (tab, ti) {
    if (tab.classList.contains('checklist') || tab.classList.contains('sem-ordenar')) return;
    var corpo = tab.tBodies[0], cab = tab.tHead;
    if (!corpo || !cab || !cab.rows.length) return;
    var linhas = Array.prototype.slice.call(corpo.rows);
    if (linhas.length < 2) return;
    if (corpo.querySelector('td[colspan], th[colspan]')) return;  // tabela com linhas de grupo
    linhas.forEach(function (tr, i) { tr.dataset.ordemOrig = i; });
    var memoria = tab.id !== 'tab-controle' && window.localStorage;
    var chaveMem = 'ordem:' + location.pathname + ':' + ti;
    var ths = Array.prototype.slice.call(cab.rows[0].cells);
    function ordena(col, dir, guardar) {
      ths.forEach(function (th) { th.classList.remove('ordem-asc', 'ordem-desc'); });
      var rows = Array.prototype.slice.call(corpo.rows);
      if (!dir) {
        rows.sort(function (a, b) { return a.dataset.ordemOrig - b.dataset.ordemOrig; });
      } else {
        ths[col].classList.add(dir === 'asc' ? 'ordem-asc' : 'ordem-desc');
        var k = rows.map(function (tr) { return { tr: tr, k: chave(valorCelula(tr.cells[col])) }; });
        k.sort(function (a, b) {
          var r = compara(a.k, b.k);
          if (a.k !== null && b.k !== null && dir === 'desc') r = -r;
          return r || (a.tr.dataset.ordemOrig - b.tr.dataset.ordemOrig);
        });
        rows = k.map(function (x) { return x.tr; });
      }
      rows.forEach(function (tr) { corpo.appendChild(tr); });
      if (guardar && memoria) {
        try { if (dir) localStorage.setItem(chaveMem, JSON.stringify({ c: col, d: dir })); else localStorage.removeItem(chaveMem); } catch (e) {}
      }
    }
    ths.forEach(function (th, col) {
      if (th.classList.contains('chk') || th.classList.contains('arrasta-col') || th.querySelector('input') || !th.textContent.trim()) return;
      th.classList.add('ordenavel');
      th.title = (th.title ? th.title + ' · ' : '') + 'Clique para ordenar (A→Z / Z→A)';
      th.addEventListener('click', function (e) {
        if (e.target.closest('input, button, a, select')) return;
        var dir = th.classList.contains('ordem-asc') ? 'desc' : th.classList.contains('ordem-desc') ? '' : 'asc';
        ordena(col, dir, true);
      });
    });
    if (memoria) {
      try {
        var s = JSON.parse(localStorage.getItem(chaveMem) || 'null');
        if (s && ths[s.c] && ths[s.c].classList.contains('ordenavel')) ordena(s.c, s.d, false);
      } catch (e) {}
    }
  });
  // v1.16: marca o rascunho como editado à mão (depois disso não é mais refeito sozinho ao abrir)
  var fe = document.getElementById('form-email');
  if (fe && fe.alterado) {
    var marca = function (e) { if (e.isTrusted !== false) fe.alterado.value = '1'; };
    fe.addEventListener('input', marca); fe.addEventListener('change', marca);
    fe.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('.sugestoes .chip')) fe.alterado.value = '1'; });
    fe.querySelectorAll('.ed-barra button, .ed-barra select, .ed-assinatura').forEach(function (b) {
      b.addEventListener('click', function () { fe.alterado.value = '1'; });
    });
  }
})();

// v1.16: botões "Abrir pasta" e "Certificado" da empresa
(function () {
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('.abrir-pasta');
    if (!b) return;
    var msg = b.parentNode.querySelector('.abrir-pasta-msg');
    var fd = new FormData(); fd.append('_csrf', b.dataset.csrf);
    b.disabled = true;
    fetch(b.dataset.url, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
      b.disabled = false;
      if (!d.ok) { if (d.configurar) location.href = d.configurar; return; }
      var txt = d.aviso ? d.aviso + '. ' : '';
      if (d.aberto) { msg.textContent = txt + 'Aberto no Explorador.'; }
      else {
        var c = d.alvo || d.caminho;
        var copia = navigator.clipboard && window.isSecureContext ? navigator.clipboard.writeText(c) : Promise.reject();
        copia.catch(function () {
          var ta = document.createElement('textarea'); ta.value = c; document.body.appendChild(ta); ta.select();
          try { document.execCommand('copy'); } catch (x) {} ta.remove();
        }).then(function () {
          msg.textContent = txt + 'Caminho copiado: ' + c + ' · Abra o Explorador (Win+E), clique na barra de endereço e cole (Ctrl+V).';
        });
      }
      setTimeout(function () { msg.textContent = ''; }, 9000);
    }).catch(function () { b.disabled = false; msg.textContent = 'Não foi possível abrir.'; });
  });
})();

