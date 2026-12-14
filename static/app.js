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

  // Checklist: marcar todos os pendentes como feito
  window.marcarRestantes = function (st) {
    document.querySelectorAll('#form-checklist tr.item').forEach(function (tr) {
      var pend = tr.querySelector('input[type=radio][value=pendente]:checked');
      var alvo = tr.querySelector('input[type=radio][value=' + st + ']');
      if (pend && alvo) alvo.checked = true;
    });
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
})();
