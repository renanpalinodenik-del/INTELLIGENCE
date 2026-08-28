(() => {
  document.querySelectorAll('select[data-auto-submit]').forEach(el => el.addEventListener('change', () => el.form.submit()));
  document.querySelectorAll('table').forEach(table => {
    if (table.parentElement && table.parentElement.classList.contains('table-wrap')) {
      table.parentElement.setAttribute('tabindex','0');
    }
  });
})();
