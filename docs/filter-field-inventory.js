'use strict';

const search = document.getElementById('field-search');
const query = document.getElementById('field-query');
const matches = document.getElementById('field-matches');
const sections = [...document.querySelectorAll('#all-fields section')];
const groups = sections.map(section => ({
  section,
  rows: [...section.querySelectorAll('tbody tr')].map(row => ({
    row,
    path: row.querySelector('code').textContent.toLowerCase()
  }))
}));

query.addEventListener('input', () => {
  const filter = query.value.trim().toLowerCase();
  let total = 0;
  for (const {section, rows} of groups) {
    let count = 0;
    for (const {row, path} of rows) {
      const match = path.includes(filter);
      row.hidden = !match;
      if (match) count++;
    }
    section.hidden = count === 0;
    total += count;
  }
  matches.textContent = filter ? total + ' matching fields' : '';
});
search.hidden = false;
