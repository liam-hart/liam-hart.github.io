(function () {
  var d = document, root = d.documentElement;
  root.classList.add('js');
  var nav = d.getElementById('site-nav');
  if (nav) {
    var b = d.createElement('button');
    b.type = 'button'; b.className = 'navtoggle'; b.setAttribute('aria-expanded', 'false');
    b.setAttribute('aria-controls', 'site-nav'); b.textContent = 'Menu';
    nav.parentNode.insertBefore(b, nav);
    b.addEventListener('click', function () {
      var o = b.getAttribute('aria-expanded') === 'true';
      b.setAttribute('aria-expanded', String(!o));
      nav.classList.toggle('open', !o);
    });
    d.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && b.getAttribute('aria-expanded') === 'true') { b.click(); b.focus(); }
    });
  }
  var f = d.getElementById('filters');
  if (f) {
    f.hidden = false;
    var cards = d.querySelectorAll('.pcard');
    f.addEventListener('click', function (e) {
      var t = e.target.closest('button'); if (!t) return;
      f.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === t)); });
      cards.forEach(function (c) { c.hidden = !(t.dataset.f === 'all' || c.dataset.type === t.dataset.f); });
    });
  }
})();
