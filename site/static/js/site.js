(function () {
  var d = document, root = d.documentElement;
  root.classList.add('js');

  /* Mobile navigation toggle */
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

  /* Presentations filter */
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

  /* Interactive gaze trace on the hero stage */
  var hero = d.getElementById('hero-stage');
  var controls = d.getElementById('scan-controls');
  var readout = d.getElementById('scan-readout');
  var replayBtn = d.getElementById('scan-replay');
  var clearBtn = d.getElementById('scan-clear');
  if (hero && controls && readout && replayBtn && clearBtn) {
    var ns = 'http://www.w3.org/2000/svg';
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var staticSvg = hero.querySelector('.scanpath');
    var wrap = hero.querySelector('.scan-wrap');
    var liveSvg = d.createElementNS(ns, 'svg');
    liveSvg.setAttribute('class', 'scan-live');
    liveSvg.setAttribute('aria-hidden', 'true');
    liveSvg.setAttribute('focusable', 'false');
    var saccG = d.createElementNS(ns, 'g');
    var fixG = d.createElementNS(ns, 'g');
    liveSvg.appendChild(saccG);
    liveSvg.appendChild(fixG);
    if (wrap) wrap.appendChild(liveSvg);

    controls.hidden = false;
    var points = [];
    var MAX_POINTS = 12;
    var lastStamp = 0;
    var customActive = false;

    function renderTrace() {
      saccG.innerHTML = '';
      fixG.innerHTML = '';
      var n = points.length;
      for (var i = 0; i < n; i++) {
        var age = (i + 1) / n; /* older fixations fade like a decaying memory trace */
        var op = 0.22 + 0.68 * age;
        if (i > 0) {
          var line = d.createElementNS(ns, 'line');
          line.setAttribute('x1', points[i - 1].x.toFixed(1));
          line.setAttribute('y1', points[i - 1].y.toFixed(1));
          line.setAttribute('x2', points[i].x.toFixed(1));
          line.setAttribute('y2', points[i].y.toFixed(1));
          line.setAttribute('stroke', '#e3c08f');
          line.setAttribute('stroke-width', '1.6');
          line.setAttribute('stroke-opacity', (op * 0.85).toFixed(2));
          saccG.appendChild(line);
        }
        var c = d.createElementNS(ns, 'circle');
        c.setAttribute('cx', points[i].x.toFixed(1));
        c.setAttribute('cy', points[i].y.toFixed(1));
        c.setAttribute('r', points[i].r.toFixed(1));
        c.setAttribute('fill', '#e3c08f');
        c.setAttribute('fill-opacity', (op * 0.36).toFixed(2));
        c.setAttribute('stroke', '#f0d9b5');
        c.setAttribute('stroke-width', '1.5');
        c.setAttribute('stroke-opacity', op.toFixed(2));
        fixG.appendChild(c);
      }
      if (customActive) {
        readout.textContent = n + (n === 1 ? ' fixation' : ' fixations') + ' | live trace';
      }
    }

    function addFixation(x, y, force) {
      var now = performance.now();
      var prev = points[points.length - 1];
      if (!force && prev) {
        var dist = Math.hypot(x - prev.x, y - prev.y);
        if (dist < 42) {
          /* Dwelling near the same spot grows the fixation circle (longer dwell) */
          if (prev.r < 34) {
            prev.r = Math.min(34, prev.r + 1.2);
            renderTrace();
          }
          return;
        }
        if (now - lastStamp < 140) return;
      }
      lastStamp = now;
      if (!customActive) {
        customActive = true;
        if (staticSvg) staticSvg.style.opacity = '0.16';
      }
      points.push({ x: x, y: y, r: force ? 18 : 13 });
      if (points.length > MAX_POINTS) points.shift();
      renderTrace();
    }

    hero.addEventListener('pointermove', function (e) {
      if (reduced || e.pointerType === 'touch') return;
      if (e.target.closest('a, button, .scan-controls')) return;
      var rect = hero.getBoundingClientRect();
      addFixation(e.clientX - rect.left, e.clientY - rect.top, false);
    });

    hero.addEventListener('click', function (e) {
      if (e.target.closest('a, button, .scan-controls')) return;
      var rect = hero.getBoundingClientRect();
      addFixation(e.clientX - rect.left, e.clientY - rect.top, true);
    });

    replayBtn.addEventListener('click', function () {
      points = [];
      customActive = false;
      saccG.innerHTML = '';
      fixG.innerHTML = '';
      if (staticSvg) {
        staticSvg.style.opacity = '';
        if (!reduced) {
          var clone = staticSvg.cloneNode(true);
          staticSvg.parentNode.replaceChild(clone, staticSvg);
          staticSvg = clone;
        }
      }
      readout.textContent = '9 fixations | move or click image to trace';
    });

    clearBtn.addEventListener('click', function () {
      points = [];
      customActive = true;
      saccG.innerHTML = '';
      fixG.innerHTML = '';
      if (staticSvg) staticSvg.style.opacity = '0';
      readout.textContent = '0 fixations | click figure to place';
    });
  }

  /* Nature-style Reading Companion tabs + scroll-spy */
  var rc = d.getElementById('reading-companion');
  if (rc) {
    var tabs = Array.prototype.slice.call(rc.querySelectorAll('[role="tab"]'));
    var panels = Array.prototype.slice.call(rc.querySelectorAll('[role="tabpanel"]'));

    function activateTab(tab, moveFocus) {
      tabs.forEach(function (t) {
        var on = t === tab;
        t.setAttribute('aria-selected', String(on));
        t.classList.toggle('rc-tab--active', on);
        if (on) t.removeAttribute('tabindex'); else t.setAttribute('tabindex', '-1');
      });
      var targetId = tab.getAttribute('aria-controls');
      panels.forEach(function (p) { p.hidden = p.id !== targetId; });
      if (moveFocus) tab.focus();
    }

    tabs.forEach(function (tab, idx) {
      tab.addEventListener('click', function () { activateTab(tab, false); });
      tab.addEventListener('keydown', function (e) {
        var next = null;
        if (e.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (next) { e.preventDefault(); activateTab(next, true); }
      });
    });

    var secLinks = Array.prototype.slice.call(rc.querySelectorAll('.rc-sec-item a'));
    var secTargets = secLinks.map(function (a) {
      var id = a.getAttribute('href').slice(1);
      return { el: d.getElementById(id), item: a.parentElement };
    }).filter(function (x) { return x.el; });

    if (secTargets.length && 'IntersectionObserver' in window) {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          secTargets.forEach(function (t) {
            t.item.classList.toggle('rc-sec-item--active', t.el === entry.target);
          });
        });
      }, { rootMargin: '-15% 0px -70% 0px', threshold: 0 });
      secTargets.forEach(function (t) { io.observe(t.el); });
    }
  }
})();
