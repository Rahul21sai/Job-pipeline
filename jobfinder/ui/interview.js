(() => {
  const root = document.querySelector('.practice');
  const steps = [...root.querySelectorAll('article')];
  const topics = [...root.querySelectorAll('[data-jump]')];
  const controls = root.querySelector('.controls');
  const done = root.querySelector('.finished');
  const back = root.querySelector('[data-prev]');
  const next = root.querySelector('[data-next]');
  const completed = new Set();
  let current = 0;

  function show(i, moveFocus = true) {
    current = i;
    steps.forEach((card, n) => {
      card.hidden = n !== i;
      topics[n].setAttribute('aria-current', n === i ? 'step' : 'false');
    });
    done.hidden = i !== steps.length;
    controls.hidden = !done.hidden;
    back.disabled = i === 0;
    const last = completed.size + Number(!completed.has(i)) === steps.length;
    next.textContent = last ? 'Finish practice' : 'Practised · Next →';
    if (moveFocus) (steps[i] || done).querySelector('h2').focus();
  }

  topics.forEach((button, i) => button.addEventListener('click', () => show(i)));
  back.addEventListener('click', () => show(current - 1));
  next.addEventListener('click', () => {
    completed.add(current);
    const button = topics[current];
    button.classList.add('checked');
    button.querySelector('span').textContent = '✓';
    button.setAttribute('aria-label', button.textContent.slice(1) + ', practised');
    root.querySelector('progress').value = completed.size;
    root.querySelector('output').textContent = completed.size + ' of ' + steps.length + ' practised';
    let i = steps.findIndex((_, n) => n > current && !completed.has(n));
    if (i < 0) i = steps.findIndex((_, n) => !completed.has(n));
    show(i < 0 ? steps.length : i);
  });
  root.querySelector('aside').hidden = false;
  show(0, false);
})();
