/* Moon landing page — dependency-free interactions. */
(() => {
  'use strict';
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ── Reveal on scroll ─────────────────────────────────────────── */
  const revealEls = document.querySelectorAll('.reveal');
  if (reduceMotion || !('IntersectionObserver' in window)) {
    revealEls.forEach((el) => el.classList.add('in'));
  } else {
    const revealIO = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add('in');
          revealIO.unobserve(entry.target);
        }
      }
    }, { rootMargin: '0px 0px -10% 0px', threshold: 0.1 });
    revealEls.forEach((el, i) => {
      el.style.transitionDelay = `${(i % 4) * 60}ms`;
      revealIO.observe(el);
    });
  }

  /* ── Sticky header ────────────────────────────────────────────── */
  const header = document.getElementById('header');
  const onScroll = () => header.classList.toggle('scrolled', window.scrollY > 12);
  onScroll();
  window.addEventListener('scroll', onScroll, { passive: true });

  /* ── Mobile nav toggle ────────────────────────────────────────── */
  const navToggle = document.getElementById('navToggle');
  const nav = document.getElementById('nav');
  if (navToggle && nav) {
    navToggle.addEventListener('click', () => {
      const open = nav.classList.toggle('open');
      navToggle.setAttribute('aria-expanded', String(open));
    });
    nav.addEventListener('click', (e) => {
      if (e.target.closest('a')) {
        nav.classList.remove('open');
        navToggle.setAttribute('aria-expanded', 'false');
      }
    });
    document.addEventListener('click', (e) => {
      if (!nav.contains(e.target) && !navToggle.contains(e.target)) {
        nav.classList.remove('open');
        navToggle.setAttribute('aria-expanded', 'false');
      }
    });
  }

  /* ── Typed terminal playback ──────────────────────────────────── */
  const typeInto = (container, lines, { onDone } = {}) => {
    container.innerHTML = '';
    const caret = document.createElement('span');
    caret.className = 'caret';

    if (reduceMotion) {
      for (const [text, cls] of lines) {
        const row = document.createElement('div');
        row.className = cls;
        row.textContent = text;
        container.appendChild(row);
      }
      if (onDone) onDone();
      return { cancel() {} };
    }

    let lineIdx = 0;
    let charIdx = 0;
    let cancelled = false;
    let timer = 0;

    const step = () => {
      if (cancelled || lineIdx >= lines.length) {
        caret.remove();
        if (onDone && !cancelled) onDone();
        return;
      }
      const [text, cls] = lines[lineIdx];
      let row = container.children[lineIdx];
      if (!row) {
        row = document.createElement('div');
        row.className = cls;
        container.appendChild(row);
      }
      charIdx += 1;
      row.textContent = text.slice(0, charIdx);
      row.appendChild(caret);

      if (charIdx < text.length) {
        timer = window.setTimeout(step, text.startsWith('$') ? 42 : 11);
      } else {
        lineIdx += 1;
        charIdx = 0;
        timer = window.setTimeout(step, lines[lineIdx] && lines[lineIdx][0].startsWith('$') ? 480 : 170);
      }
    };
    timer = window.setTimeout(step, 380);
    return { cancel() { cancelled = true; window.clearTimeout(timer); } };
  };

  /* Hero session */
  const heroTerminal = document.getElementById('heroTerminal');
  const heroLines = [
    ['$ moon', 't-prompt'],
    ['  ▸ add retry with backoff to api_client.py', 't-muted'],
    ['', ''],
    ['  └ Reading api_client.py', 't-muted'],
    ['  └ Applying patch (api_client.py)', 't-muted'],
    ['  ✓ wrote api_client.py — 12 lines changed', 't-ok'],
    ['', ''],
    ['  └ Bash (python -m pytest -q)', 't-muted'],
    ['  8 passed in 0.41s', ''],
    ['', ''],
    ['  ✓ done — !changes to review, !undo to revert', 't-ok'],
    ['$ ', 't-prompt'],
  ];
  if (heroTerminal) typeInto(heroTerminal, heroLines);

  /* Demo scenarios */
  const scenarios = {
    fix: {
      title: 'moon — python -m pytest',
      lines: [
        ['$ moon', 't-prompt'],
        ['  ▸ the checkout test is flaky — fix it', 't-muted'],
        ['', ''],
        ['  └ Reading tests/test_checkout.py', 't-muted'],
        ['  └ Patch (tests/test_checkout.py)', 't-muted'],
        ['  ✓ wrote tests/test_checkout.py — 9 lines', 't-ok'],
        ['', ''],
        ['  └ Bash (python -m pytest tests/test_checkout.py -q)', 't-muted'],
        ['  FAILED — AssertionError: expected 200, got 503', 't-muted'],
        ['  └ feeding output back to the model…', 't-muted'],
        ['  └ Patch (src/payments.py)', 't-muted'],
        ['  ✓ wrote src/payments.py — 5 lines', 't-ok'],
        ['', ''],
        ['  └ Bash (python -m pytest -q)', 't-muted'],
        ['  24 passed in 0.62s', 't-ok'],
        ['', ''],
        ['  ✓ loop closed in 2 passes · $0.00', 't-ok'],
      ],
    },
    feature: {
      title: 'moon — new endpoint',
      lines: [
        ['$ moon', 't-prompt'],
        ['  ▸ add GET /healthz that reports git sha and uptime', 't-muted'],
        ['', ''],
        ['  └ Reading app.py, requirements.txt, .git/HEAD', 't-muted'],
        ['  └ Write (app.py)', 't-muted'],
        ['  ✓ wrote app.py — 31 lines', 't-ok'],
        ['', ''],
        ['  └ Bash (python -c "import app")', 't-muted'],
        ['  [done]', 't-muted'],
        ['  ✓ wrote app.py · verified on disk', 't-ok'],
        ['', ''],
        ['  try it: curl localhost:5000/healthz', 't-muted'],
      ],
    },
    undo: {
      title: 'moon — !undo',
      lines: [
        ['$ !changes 3', 't-prompt'],
        ['  19:50:55  write    src/payments.py (5 lines)', 't-muted'],
        ['  19:50:41  command  python -m pytest -q', 't-muted'],
        ['  19:50:38  write    tests/test_checkout.py (9 lines)', 't-muted'],
        ['', ''],
        ['$ !undo', 't-prompt'],
        ['  Reverted 2 files to pre-session state:', 't-muted'],
        ['    src/payments.py', 't-file'],
        ['    tests/test_checkout.py', 't-file'],
        ['  ✓ change log updated — nothing lost, nothing hidden', 't-ok'],
      ],
    },
  };

  const demoPanel = document.getElementById('demoPanel');
  const demoTitle = document.getElementById('demoTitle');
  const demoTabs = Array.from(document.querySelectorAll('.demo-tab'));
  let currentDemo = null;

  const playScenario = (key, tab) => {
    const s = scenarios[key];
    if (!s || !demoPanel) return;
    if (currentDemo) currentDemo.cancel();
    demoTitle.textContent = s.title;
    demoPanel.setAttribute('aria-labelledby', tab.id);
    currentDemo = typeInto(demoPanel, s.lines);
    demoTabs.forEach((t) => {
      const active = t === tab;
      t.classList.toggle('active', active);
      t.setAttribute('aria-selected', String(active));
    });
  };

  if (demoPanel && demoTabs.length) {
    demoTabs.forEach((tab) => {
      tab.addEventListener('click', () => playScenario(tab.dataset.scenario, tab));
    });
    /* Autoplay when the demo scrolls into view — once. */
    if ('IntersectionObserver' in window && !reduceMotion) {
      const demoIO = new IntersectionObserver((entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          playScenario('fix', demoTabs[0]);
          demoIO.disconnect();
        }
      }, { threshold: 0.25 });
      demoIO.observe(demoPanel);
    } else {
      playScenario('fix', demoTabs[0]);
    }
  }

  /* ── Card light follows the pointer ───────────────────────────── */
  if (!reduceMotion) {
    document.querySelectorAll('.card').forEach((card) => {
      card.addEventListener('mousemove', (e) => {
        const r = card.getBoundingClientRect();
        card.style.setProperty('--x', `${e.clientX - r.left}px`);
        card.style.setProperty('--y', `${e.clientY - r.top}px`);
      });
    });
  }

  /* ── Count-up stats ───────────────────────────────────────────── */
  const stats = document.querySelectorAll('[data-count]');
  const animateStats = () => stats.forEach((el) => {
    const target = Number(el.dataset.count || 0);
    const suffix = el.dataset.suffix || '';
    if (reduceMotion) { el.textContent = String(target) + suffix; return; }
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / 1100, 1);
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - p, 3)))) + suffix;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  if (stats.length) {
    const statsEl = document.getElementById('stats');
    if ('IntersectionObserver' in window && statsEl && !reduceMotion) {
      const statIO = new IntersectionObserver((entries) => {
        if (entries.some((e) => e.isIntersecting)) { animateStats(); statIO.disconnect(); }
      }, { threshold: .35 });
      statIO.observe(statsEl);
    } else {
      animateStats();
    }
  }

  /* ── Duplicate ticker content for a seamless marquee ──────────── */
  const ticker = document.getElementById('tickerTrack');
  if (ticker) ticker.innerHTML += ticker.innerHTML;

  /* ── Copy install command ─────────────────────────────────────── */
  const copyBtn = document.getElementById('copyCmd');
  if (copyBtn) {
    const command = 'git clone https://github.com/n7xRqLm4Wk9/moon-test.git && cd moon-test && ./install.sh';
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(command);
        copyBtn.textContent = 'Copied ✓';
      } catch (_) {
        copyBtn.textContent = command;
      }
      window.setTimeout(() => {
        copyBtn.innerHTML = 'Copy install command <span aria-hidden="true">⧉</span>';
      }, 2400);
    });
  }
})();
