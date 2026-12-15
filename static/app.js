// Seleção de linhas e ações em lote
(function () {
  function atualizaContagem() {
    var n = document.querySelectorAll('input.sel:checked').length;
    var el = document.getElementById('n-sel');
    if (el) el.textContent = n;
  }
  document.querySelectorAll('.sel-todos').forEach(function (t) {
    t.addEventListener('change', function () {
      document.querySelectorAll('input.sel').forEach(function (c) { c.checked = t.checked; });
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
            if (ult) ult.innerHTML = '<small>' + j.usuario + '<br>' + j.quando + '</small>';
            var prog = document.getElementById('progresso');
            if (prog) prog.textContent = j.feitos + '/' + j.n_itens;
            if (aviso) { aviso.textContent = 'Salvo ✓'; aviso.className = 'salvando ok'; }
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
    function insere(html) { volta(); document.execCommand('insertHTML', false, html); guarda(); }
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
        ['cc', 'cco'].forEach(function (k) {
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
    var ass = ed.querySelector('.ed-assinatura');
    if (ass) {
      ass.addEventListener('mousedown', function (e) { e.preventDefault(); });
      ass.addEventListener('click', function () { insere(ed.querySelector('.tpl-assinatura').innerHTML); });
    }
    // Linhas condicionais: <div class="cond" data-cond="NOME"> (aparece destacado com a etiqueta)
    function condAtual() {
      var sel = window.getSelection(), n = sel.rangeCount ? sel.anchorNode : null;
      while (n && n !== area) { if (n.nodeType === 1 && n.classList.contains('cond')) return n; n = n.parentNode; }
      return null;
    }
    function nomesExistentes() {
      var vistos = [];
      document.querySelectorAll('.ed-area .cond').forEach(function (c) {
        if (vistos.indexOf(c.dataset.cond) < 0) vistos.push(c.dataset.cond);
      });
      return vistos;
    }
    function pedeNome(atual) {
      var ex = nomesExistentes();
      var n = prompt('Nome da condição (ex.: DIFAL, ICMS, IRRF):' + (ex.length ? '\nJá usadas: ' + ex.join(', ') : ''), atual || '');
      return n === null ? null : n.trim();
    }
    function criaCond() {
      volta();
      var sel = window.getSelection();
      if (!sel.rangeCount) return;
      var r = sel.getRangeAt(0);
      // separa texto solto em linhas (<div>) para poder envolver linhas inteiras
      var soltos = [], blocos = /^(DIV|P|UL|OL|H1|H2|H3|BLOCKQUOTE|TABLE)$/;
      Array.prototype.slice.call(area.childNodes).forEach(function (n) {
        if (n.nodeType === 3 || (n.nodeType === 1 && !blocos.test(n.tagName))) soltos.push(n);
        else if (soltos.length) { embrulha(soltos); soltos = []; }
      });
      if (soltos.length) embrulha(soltos);
      function embrulha(lista) {
        var d = document.createElement('div');
        area.insertBefore(d, lista[0]);
        lista.forEach(function (n) { d.appendChild(n); });
      }
      var pai = area, dentro = condAtual();
      if (dentro) pai = dentro;
      var linhas = Array.prototype.slice.call(pai.children).filter(function (c) { return r.intersectsNode(c); });
      if (!linhas.length) { alert('Selecione as linhas que devem ficar condicionais.'); return; }
      var nome = pedeNome('');
      if (!nome) return;
      var box = document.createElement('div');
      box.className = 'cond'; box.dataset.cond = nome;
      pai.insertBefore(box, linhas[0]);
      linhas.forEach(function (l) { box.appendChild(l); });
      guarda();
    }
    ed.querySelectorAll('.ed-cond').forEach(function (b) {
      b.addEventListener('mousedown', function (e) { e.preventDefault(); });
      b.addEventListener('click', function () {
        if (b.dataset.acao === 'criar') return criaCond();
        volta();
        var c = condAtual();
        if (!c) { alert('Clique dentro de um trecho condicional primeiro.'); return; }
        if (b.dataset.acao === 'renomear') {
          var n = pedeNome(c.dataset.cond);
          if (n) c.dataset.cond = n;
        } else {
          while (c.firstChild) c.parentNode.insertBefore(c.firstChild, c);
          c.parentNode.removeChild(c);
        }
      });
    });
    var form = ed.closest('form');
    if (form) form.addEventListener('submit', function () { campo.value = area.innerHTML; });
  });
})();
