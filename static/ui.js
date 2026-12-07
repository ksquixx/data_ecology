(() => {
  document.querySelectorAll('body > nav > a').forEach(link => {
    const current = location.pathname;
    if (link.pathname === current || (link.pathname === '/archive' && current.startsWith('/files/'))) {
      link.classList.add('active'); link.setAttribute('aria-current', 'page');
    }
  });
  const weights = [...document.querySelectorAll('.weight-input')];
  const output = document.getElementById('weight-total');
  if (weights.length && output) {
    const update = () => {
      const sum = weights.reduce((value, input) => value + Number(input.value), 0);
      const valid = weights.every(input => input.value !== '' && Number.isFinite(Number(input.value))) && Math.abs(sum - 100) < 0.000001;
      output.textContent = `${Number(sum.toFixed(6))}% ${valid ? '— всё верно' : '— нужно 100%'}`;
      output.parentElement.classList.toggle('invalid', !valid);
      weights[0].setCustomValidity(valid ? '' : 'Сумма четырёх весов должна равняться 100%.');
    };
    weights.forEach(input => input.addEventListener('input', update)); update();
  }

  const archive = document.getElementById('archive-results');
  if (!archive) return;

  const notice = document.getElementById('archive-notice');
  const checkboxes = () => [...archive.querySelectorAll('input[name="file_ids"]')];
  let noticeTimer;

  const showNotice = (message) => {
    clearTimeout(noticeTimer);
    notice.textContent = message;
    noticeTimer = setTimeout(() => { notice.textContent = ''; }, 8000);
  };

  const updateSelection = () => {
    const form = archive.querySelector('#archive-bulk-delete');
    if (!form) return;
    const boxes = checkboxes();
    const checked = boxes.filter(box => box.checked);
    const selected = checked.length;
    form.hidden = boxes.length === 0;
    form.querySelector('button').disabled = selected === 0;
    const archiveButton = form.querySelector('[data-bulk-archive]');
    if (archiveButton) {
      archiveButton.disabled = selected === 0 || checked.some(box => !box.hasAttribute('data-archivable'));
    }
    form.querySelector('.archive-selection').textContent = `Выбрано: ${selected}`;
    const selectAll = archive.querySelector('.archive-select-all');
    selectAll.hidden = boxes.length === 0;
    selectAll.checked = selected > 0 && selected === boxes.length;
    selectAll.indeterminate = selected > 0 && selected < boxes.length;
  };

  archive.addEventListener('change', event => {
    if (event.target.matches('.archive-select-all')) {
      checkboxes().forEach(box => { box.checked = event.target.checked; });
    }
    updateSelection();
  });
  updateSelection();

  archive.addEventListener('submit', async event => {
    const form = event.target;
    if (!form.matches('[data-archive-action]')) return;
    event.preventDefault();
    if (archive.hasAttribute('aria-busy')) return;

    const bulk = form.id === 'archive-bulk-delete';
    const rowId = form.closest('tr')?.id;
    const data = new FormData(form);
    const button = event.submitter || form.querySelector('button');
    archive.setAttribute('aria-busy', 'true');
    button.disabled = true;
    try {
      const action = button.hasAttribute('formaction') ? button.formAction : form.action;
      const response = await fetch(action, {method: 'POST', body: data});
      const documentAfter = new DOMParser().parseFromString(await response.text(), 'text/html');
      const updated = documentAfter.getElementById('archive-results');
      if (!response.ok || !updated) {
        const error = documentAfter.querySelector('main > section > p');
        showNotice(response.ok ? 'Обновите страницу и войдите в систему.' :
          error?.textContent || 'Операция не выполнена.');
        return;
      }

      const selected = new Set(checkboxes().filter(box => box.checked).map(box => box.value));
      const expanded = [...archive.querySelectorAll('.row-actions[open]')].map(item => item.closest('tr').id);
      const oldScroll = archive.querySelector('.scroll').scrollLeft;
      const scrollY = window.scrollY;
      const filterCount = document.querySelector('.filters .tag');
      const newCount = documentAfter.querySelector('.filters .tag');
      if (filterCount && newCount) filterCount.textContent = newCount.textContent;
      archive.replaceChildren(...updated.childNodes);
      expanded.forEach(id => {
        const details = document.getElementById(id)?.querySelector('.row-actions');
        if (details) details.open = true;
      });
      if (!bulk) {
        checkboxes().forEach(box => { box.checked = selected.has(box.value); });
        document.getElementById(rowId)?.querySelector('.row-actions > summary')?.focus({preventScroll: true});
      }
      updateSelection();
      archive.querySelector('.scroll').scrollLeft = oldScroll;
      window.scrollTo(window.scrollX, scrollY);
      const message = documentAfter.querySelector('main > aside:last-of-type')?.textContent;
      if (message) showNotice(message);
    } catch {
      showNotice('Связь с сервером прервалась. Обновите список, чтобы проверить результат.');
    } finally {
      archive.removeAttribute('aria-busy');
      button.disabled = false;
      updateSelection();
    }
  });
})();
