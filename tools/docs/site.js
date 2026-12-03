(() => {
  const data = JSON.parse(document.querySelector('#site-data').textContent);
  const labels = data.labels;
  const menu = document.querySelector('.docs-menu');
  const toggle = document.querySelector('[data-menu-toggle]');
  const closeMenu = (restoreFocus = false) => {
    const wasOpen = menu.open;
    menu.open = false;
    document.body.classList.remove('directory-open');
    if (restoreFocus && wasOpen) toggle.focus();
  };
  menu.addEventListener('toggle', () => {
    document.body.classList.toggle('directory-open', menu.open);
  });
  document.querySelector('[data-scrim]')?.addEventListener('click', () => closeMenu(true));
  document.querySelectorAll('.docs-menu a').forEach(link => link.addEventListener('click', () => closeMenu()));
  document.addEventListener('click', event => {
    if (menu.open && !menu.contains(event.target)) closeMenu();
  });

  document.querySelectorAll('pre').forEach(pre => {
    const code = pre.querySelector('code');
    if (!code) return;
    const block = document.createElement('div');
    block.className = 'code-block';
    pre.before(block);
    const toolbar = document.createElement('div');
    toolbar.className = 'code-toolbar';
    const language = document.createElement('span');
    language.textContent = Array.from(code.classList).find(c => c.startsWith('language-'))?.slice(9) || '';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'copy';
    button.textContent = labels.copy;
    button.setAttribute('aria-label', labels.copy);
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(code.textContent);
        button.textContent = labels.copied;
      } catch {
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        button.textContent = labels.select;
      }
      setTimeout(() => { button.textContent = labels.copy; }, 1800);
    });
    toolbar.append(language, button);
    block.append(toolbar, pre);
  });

  const dialog = document.querySelector('#search-dialog');
  const input = dialog.querySelector('input');
  const results = dialog.querySelector('[data-results]');
  let previousFocus;
  const plain = text => text.replace(/```[\s\S]*?```/g, '').replace(/[#*`|\[\]]/g, '').replace(/\s+/g, ' ').trim();
  const render = () => {
    const query = input.value.trim().normalize('NFKC').toLocaleLowerCase();
    const words = query.split(/\s+/).filter(Boolean);
    const alternatives = word => data.search_aliases?.find(group => group.includes(word)) || [word];
    const matches = data.search.map(page => {
      const title = page.title.normalize('NFKC').toLocaleLowerCase();
      const text = (title + ' ' + page.text).normalize('NFKC').toLocaleLowerCase();
      const score = words.every(word => alternatives(word).some(term => text.includes(term)))
        ? words.reduce((sum, word) => sum + (title.includes(word) ? 4 : 0) + (text.includes(word) ? 2 : 1), 0) : -1;
      return {page, score};
    }).filter(item => item.score >= 0).sort((a, b) => b.score - a.score).slice(0, 10).map(item => item.page);
    results.replaceChildren();
    for (const page of matches) {
      const link = document.createElement('a');
      link.href = page.url;
      const title = document.createElement('strong');
      title.textContent = page.title;
      const description = document.createElement('span');
      const body = plain(page.text);
      const start = words.length ? body.toLocaleLowerCase().indexOf(words[0]) : 0;
      description.textContent = (start > 35 ? '…' : '') + body.slice(Math.max(0, start - 35), Math.max(0, start - 35) + 150);
      link.append(title, description);
      results.append(link);
    }
    if (!matches.length) {
      const empty = document.createElement('p');
      empty.textContent = labels.no_results;
      results.append(empty);
    }
  };
  const open = () => {
    closeMenu();
    previousFocus = document.activeElement;
    dialog.showModal();
    input.value = '';
    render();
    input.focus();
  };
  dialog.addEventListener('close', () => previousFocus?.focus());
  document.querySelector('[data-search]').addEventListener('click', open);
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  results.addEventListener('click', event => { if (event.target.closest('a')) dialog.close(); });
  input.addEventListener('input', render);
  input.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown') { event.preventDefault(); results.querySelector('a')?.focus(); }
    if (event.key === 'Enter') { event.preventDefault(); results.querySelector('a')?.click(); }
  });
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      if (!dialog.open) open();
    }
    if (event.key === 'Escape') {
      if (dialog.open) { event.preventDefault(); dialog.close(); }
      closeMenu(true);
    }
  });

  const switchLanguage = () => {
    let hash;
    try { hash = decodeURIComponent(location.hash.slice(1)); } catch { return; }
    if (data.aliases?.[hash] && data.aliases[hash] !== hash) {
      hash = data.aliases[hash];
      history.replaceState(null, '', '#' + hash);
      document.getElementById(hash)?.scrollIntoView();
    }
    const target = data.switches[hash];
    if (target) document.querySelector('[data-language-link]').href = target;
  };
  window.addEventListener('hashchange', switchLanguage);
  switchLanguage();

  document.querySelectorAll('.guide h2[id], .guide h3[id], .guide h4[id]').forEach(heading => {
    if (heading.closest('.instruction-document')) return;
    const link = document.createElement('a');
    link.className = 'heading-link';
    link.href = '#' + heading.id;
    link.textContent = '#';
    link.setAttribute('aria-label', labels.copy_link + ': ' + heading.textContent);
    link.title = labels.copy_link;
    link.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(new URL(link.href, location.href).href); }
      catch { /* The normal anchor still provides a selectable URL. */ }
    });
    heading.append(link);
  });
  document.querySelectorAll('[data-expand-instruction]').forEach(button => {
    button.addEventListener('click', () => {
      const expanded = button.getAttribute('aria-pressed') !== 'true';
      button.setAttribute('aria-pressed', String(expanded));
      button.textContent = expanded ? labels.collapse_instruction : labels.expand_instruction;
      button.closest('.instruction-file').classList.toggle('expanded', expanded);
    });
  });
  document.querySelectorAll('.instruction-toc a').forEach(link => {
    link.addEventListener('click', event => {
      event.preventDefault();
      const target = document.getElementById(link.hash.slice(1));
      const viewer = link.closest('.instruction-file').querySelector('.instruction-document');
      if (link.closest('.instruction-file').classList.contains('expanded')) target.scrollIntoView();
      else viewer.scrollTo({top: target.getBoundingClientRect().top - viewer.getBoundingClientRect().top + viewer.scrollTop - 20});
      target.tabIndex = -1;
      target.focus({preventScroll: true});
    });
  });

  const headings = Array.from(document.querySelectorAll('.guide h2'));
  const readingHeadings = Array.from(document.querySelectorAll('.guide h2, .guide h3, .guide h4[id]'))
    .filter(heading => !heading.closest('.instruction-document'));
  const readingTargets = Array.from(document.querySelectorAll('.guide h2, .guide h3, .guide h4[id], .guide [data-reading-target]'))
    .filter(target => !target.closest('.instruction-document'));
  const links = document.querySelectorAll('[data-section-link]');
  const groups = document.querySelectorAll('[data-chapter]');
  const readingLinks = document.querySelectorAll('[data-reading-link]');
  let current, scheduled = false;
  const update = () => {
    scheduled = false;
    const readingLine = document.querySelector('.site-header').getBoundingClientRect().bottom + 55;
    const active = headings.filter(heading => heading.getBoundingClientRect().top <= readingLine).at(-1) || headings[0];
    if (!active) return;
    const reading = readingHeadings.filter(heading => heading.getBoundingClientRect().top <= readingLine).at(-1) || active;
    const readingTarget = readingTargets.filter(target => target.getBoundingClientRect().top <= readingLine).at(-1) || reading;
    const target = data.switches[readingTarget.id];
    if (target) document.querySelector('[data-language-link]').href = target;
    readingLinks.forEach(link => {
      const selected = link.dataset.readingLink === reading.id;
      link.classList.toggle('active', selected);
      if (selected) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
    if (active.id === current) return;
    current = active.id;
    const chapterLabel = document.querySelector('[data-current-chapter]');
    if (chapterLabel) {
      chapterLabel.textContent = active.textContent.replace(/#$/, '').trim();
      chapterLabel.hidden = false;
      toggle.title = chapterLabel.textContent;
    }
    document.querySelectorAll('[data-directory-chapter]').forEach(link => {
      const selected = link.dataset.directoryChapter === current;
      link.classList.toggle('active', selected);
      if (selected) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
    links.forEach(link => {
      const selected = link.dataset.sectionLink === current;
      link.classList.toggle('active', selected);
      if (selected) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
    groups.forEach(group => {
      const selected = group.dataset.chapter === current;
      group.classList.toggle('active', selected);
      group.open = selected;
    });
    const sidebar = document.querySelector('.sidebar');
    const selected = sidebar?.querySelector('.chapter-group.active > summary');
    if (selected && sidebar.getClientRects().length) {
      const bounds = sidebar.getBoundingClientRect(), item = selected.getBoundingClientRect();
      if (item.top < bounds.top) sidebar.scrollTop += item.top - bounds.top;
      else if (item.bottom > bounds.bottom) sidebar.scrollTop += item.bottom - bounds.bottom;
    }
  };
  window.addEventListener('scroll', () => {
    if (!scheduled) { scheduled = true; requestAnimationFrame(update); }
  }, {passive: true});
  update();
  // Opening a deep link should start at that section after code toolbars are built.
  // Keep smooth scrolling for subsequent in-page navigation.
  const openLinkedContent = () => {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
    const target = document.getElementById(id);
    if (!target) return;
    let parent = target;
    while (parent) {
      if (parent.matches('details')) parent.open = true;
      parent = parent.parentElement;
    }
    target.scrollIntoView({behavior: 'instant', block: 'start'});
    update();
  };
  window.addEventListener('hashchange', openLinkedContent);
  if (location.hash) requestAnimationFrame(openLinkedContent);
})();
