/* Moon landing page — tiny, dependency-free interactions. */
(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* Reveal on scroll */
  const reveals = document.querySelectorAll('.reveal');
  if (reduceMotion || !('IntersectionObserver' in window)) {
    reveals.forEach(el => el.classList.add('in'));
  } else {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('in');
          observer.unobserve(entry.target);
        }
      });
    }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
    reveals.forEach((el, i) => {
      el.style.transitionDelay = `${Math.min(i % 6, 5) * 70}ms`;
      observer.observe(el);
    });
  }

  /* Header background after scroll */
  const header = document.getElementById('header');
  const onScroll = () => header.classList.toggle('scrolled', window.scrollY > 24);
  onScroll();
  window.addEventListener('scroll', onScroll, { passive: true });

  /* Terminal typing demo */
  const terminal = document.getElementById('terminal');
  const lines = [
    ['$ moon', 'prompt'],
    ['  ▸ add email validation to utils.py', 'muted'],
    ['  └ Reading file (utils.py)', 'muted'],
    ['  └ Applying patch (utils.py)', 'muted'],
    ['  ✓ wrote utils.py (42 lines)', 'ok'],
    ['  └ Bash (python -m pytest -q)', 'muted'],
    ['  8 passed', ''],
    ['  · !changes to review everything', 'muted'],
  ];

  const renderAll = () => {
    terminal.innerHTML = '';
    lines.forEach(([text, cls]) => {
      const div = document.createElement('div');
      div.className = cls;
      div.textContent = text;
      terminal.appendChild(div);
    });
  };

  if (reduceMotion) {
    renderAll();
  } else {
    let line = 0, char = 0;
    const caret = document.createElement('span');
    caret.className = 'caret';
    const step = () => {
      if (line >= lines.length) {
        caret.remove();
        return;
      }
      const [text, cls] = lines[line];
      let row = terminal.children[line];
      if (!row) {
        row = document.createElement('div');
        row.className = cls;
        terminal.appendChild(row);
      }
      if (char === 0) row.appendChild(caret);
      char += 1;
      row.textContent = text.slice(0, char);
      if (char === 0) row.appendChild(caret);
      else row.appendChild(caret);
      if (char < text.length) {
        window.setTimeout(step, text.startsWith('$') ? 55 : 14);
      } else {
        line += 1; char = 0;
        window.setTimeout(step, line === 1 ? 420 : 220);
      }
    };
    window.setTimeout(step, 500);
  }

  /* Card light follows the pointer */
  document.querySelectorAll('.card').forEach((card) => {
    card.addEventListener('mousemove', (e) => {
      const r = card.getBoundingClientRect();
      card.style.setProperty('--x', `${e.clientX - r.left}px`);
      card.style.setProperty('--y', `${e.clientY - r.top}px`);
    });
  });

  /* Count-up stats */
  const stats = document.querySelectorAll('[data-count]');
  const animateStats = () => stats.forEach((el) => {
    const target = Number(el.dataset.count || 0);
    if (reduceMotion || target === 0) { el.textContent = String(target); return; }
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / 1100, 1);
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - p, 3))));
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  if ('IntersectionObserver' in window && !reduceMotion) {
    const statObserver = new IntersectionObserver((entries) => {
      if (entries.some(e => e.isIntersecting)) { animateStats(); statObserver.disconnect(); }
    }, { threshold: .4 });
    statObserver.observe(document.getElementById('stats'));
  } else {
    animateStats();
  }

  /* Copy install command */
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
