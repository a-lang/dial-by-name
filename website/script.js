(() => {
  'use strict';

  const root = document.documentElement;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const isEn = () => root.lang === 'en';

  const langButton = document.querySelector('[data-lang-toggle]');
  const menuButton = document.querySelector('[data-menu-toggle]');
  const mobileMenu = document.querySelector('[data-mobile-menu]');
  const metaDescription = document.querySelector('meta[name="description"]');

  /* ---------- language ---------- */
  const LANG_KEY = 'dbn-lang';

  function updateLabels() {
    const en = isEn();

    if (langButton) {
      langButton.setAttribute('aria-label', en ? 'Switch to Chinese' : '切換成英文');
    }

    if (menuButton) {
      const open = document.body.classList.contains('menu-open');
      menuButton.setAttribute('aria-label',
        open ? (en ? 'Close menu' : '關閉選單') : (en ? 'Open menu' : '開啟選單'));
    }
  }

  function applyLang(lang, persist) {
    const en = lang === 'en';
    root.lang = en ? 'en' : 'zh-Hant';

    const title = en ? root.dataset.titleEn : root.dataset.titleZh;
    const description = en ? root.dataset.descEn : root.dataset.descZh;

    if (title) document.title = title;
    if (description && metaDescription) metaDescription.setAttribute('content', description);

    updateLabels();

    if (persist) {
      try { localStorage.setItem(LANG_KEY, en ? 'en' : 'zh'); } catch (_) { /* storage may be blocked */ }
    }
  }

  let savedLang = null;
  try { savedLang = localStorage.getItem(LANG_KEY); } catch (_) { /* storage may be blocked */ }

  applyLang(savedLang === 'en' ? 'en' : 'zh', false);

  if (langButton) {
    langButton.addEventListener('click', () => applyLang(isEn() ? 'zh' : 'en', true));
  }

  /* ---------- mobile menu ---------- */
  function setMenu(open, restoreFocus) {
    document.body.classList.toggle('menu-open', open);

    if (menuButton) menuButton.setAttribute('aria-expanded', String(open));
    if (mobileMenu) mobileMenu.inert = !open;

    updateLabels();

    if (!open && restoreFocus && menuButton) menuButton.focus();
  }

  if (menuButton) {
    menuButton.addEventListener('click', () => {
      setMenu(!document.body.classList.contains('menu-open'), false);
    });
  }

  document.querySelectorAll('[data-menu-link]').forEach((link) => {
    link.addEventListener('click', () => setMenu(false, false));
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && document.body.classList.contains('menu-open')) {
      setMenu(false, true);
    }
  });

  /* ---------- tagline: split into words ---------- */
  document.querySelectorAll('[data-tagline]').forEach((line) => {
    const text = line.textContent.trim();
    const zh = line.dataset.lang === 'zh';
    const tokens = zh ? Array.from(text) : text.split(/\s+/);

    line.textContent = '';

    tokens.forEach((token, index) => {
      if (!token) return;

      const word = document.createElement('span');
      word.className = 'tag-word';
      word.textContent = token;
      line.appendChild(word);

      if (!zh && index < tokens.length - 1) {
        line.appendChild(document.createTextNode(' '));
      }
    });
  });

  const tagWords = document.querySelectorAll('.tag-word');

  if (reduceMotion.matches) {
    tagWords.forEach((word) => word.classList.add('on'));
  } else {
    const tagObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('on');
          observer.unobserve(entry.target);
        }
      });
    }, { rootMargin: '0px 0px -20% 0px', threshold: 0 });

    tagWords.forEach((word) => tagObserver.observe(word));
  }

  /* ---------- scroll reveals ---------- */
  const revealItems = document.querySelectorAll('.reveal');

  if (reduceMotion.matches) {
    revealItems.forEach((item) => item.classList.add('on'));
  } else {
    const revealObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('on');
          observer.unobserve(entry.target);
        }
      });
    }, { rootMargin: '0px 0px -40px 0px', threshold: 0.12 });

    revealItems.forEach((item) => revealObserver.observe(item));
  }
})();
