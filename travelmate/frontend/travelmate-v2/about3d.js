(() => {
  'use strict';
  if (window.tm?.route !== 'about') return;
  const article = document.querySelector('.tm-doc');
  if (!article) return;
  document.body.classList.add('tm-cinematic-page');
  article.classList.add('tm-cinematic');
  const sourceCards = [...document.querySelectorAll('#home .tm-dest')];
  const places = ['Sa Pa', 'Huế', 'Đà Lạt'].map(name => {
    const card = sourceCards.find(el => el.querySelector('h3')?.textContent === name);
    return {name, image: card?.querySelector('img')?.src, description: card?.querySelector('p')?.textContent};
  }).filter(place => place.image);
  if (!places.length) return;
  const esc = window.tm.esc;
  const hero = document.createElement('section');
  hero.className = 'tm-cinema';
  hero.setAttribute('aria-label', 'Khám phá điểm đến Việt Nam');
  hero.innerHTML = `
    <div class="tm-cinema-slides">${places.map((p, i) => `
      <div class="tm-cinema-slide ${i === 0 ? 'active' : ''}" aria-hidden="${i !== 0}">
        <img src="${esc(p.image)}" alt="" ${i === 0 ? 'fetchpriority="high"' : 'loading="eager"'}>
        <div class="tm-cinema-title"><span>CHẠM VÀO</span><strong>${esc(p.name)}</strong></div>
      </div>`).join('')}</div>
    <div class="tm-cinema-haze" aria-hidden="true"></div>
    <div class="tm-cinema-intro"><p>TRAVELMATE · VIỆT NAM</p><h1>Mỗi chuyến đi,<br>một câu chuyện mới.</h1><p>Lên lịch trình theo ngày, thời tiết và ngân sách của bạn.</p></div>
    <div class="tm-cinema-picker" aria-label="Chọn cảnh">${places.map((p, i) => `<button type="button" aria-label="Xem ${esc(p.name)}" aria-pressed="${i === 0}" data-scene="${i}"><img src="${esc(p.image)}" alt=""><span>${esc(p.name)}</span></button>`).join('')}</div>
    <button class="tm-cinema-pause" type="button" aria-pressed="false">Tạm dừng trình chiếu</button>
    <form class="tm-cinema-search" method="get">
      <input type="hidden" name="view" value="create">
      <label>Điểm đến<select name="destination">${places.map(p => `<option>${esc(p.name)}</option>`).join('')}</select></label>
      <label>Ngày đi<input type="date" name="start" required></label>
      <label>Ngày về<input type="date" name="end" required></label>
      <label>Số người<input type="number" name="people" min="1" max="50" value="2" required></label>
      <button type="submit">Lên lịch trình <span>↗</span></button>
    </form>`;
  article.prepend(hero);
  const gallery = document.createElement('section');
  gallery.className = 'tm-cinema-gallery';
  gallery.innerHTML = '<div class="tm-cinema-heading"><h2>Chuyến đi tiếp theo của bạn</h2><a href="?view=explore">Khám phá thêm ↗</a></div><div class="tm-cinema-grid"></div>';
  const grid = gallery.querySelector('.tm-cinema-grid');
  sourceCards.forEach(card => grid.append(card.cloneNode(true)));
  const credits = document.querySelector('#home .tm-credits');
  if (credits) gallery.append(credits.cloneNode(true));
  hero.after(gallery);
  const slides = [...hero.querySelectorAll('.tm-cinema-slide')];
  const buttons = [...hero.querySelectorAll('[data-scene]')];
  const pause = hero.querySelector('.tm-cinema-pause');
  const preference = matchMedia('(prefers-reduced-motion: reduce)');
  let current = 0, animation, timer, paused = preference.matches;
  let visible = true;
  const schedule = () => {
    clearTimeout(timer);
    if (!paused && !preference.matches && !document.hidden && visible && !hero.matches(':focus-within,:hover')) {
      timer = setTimeout(() => select((current + 1) % slides.length), 6500);
    }
  };
  const select = index => {
    animation?.cancel();
    slides.forEach((slide, i) => {
      slide.classList.toggle('active', i === index);
      slide.classList.remove('outgoing');
      slide.setAttribute('aria-hidden', String(i !== index));
      buttons[i].setAttribute('aria-pressed', String(i === index));
    });
    const previous = current;
    current = index;
    if (previous !== index && !preference.matches) {
      slides[previous].classList.add('outgoing');
      const incoming = slides[index];
      animation = incoming.animate(Array.from({length: 25}, (_, step) => {
        const edge = (step / 24) * 140 - 20;
        return {maskImage: `linear-gradient(to left, #000 ${edge - 20}%, transparent ${edge + 20}%)`};
      }), {duration: 1250, easing: 'cubic-bezier(.65,0,.35,1)'});
      animation.onfinish = () => slides[previous].classList.remove('outgoing');
    }
    schedule();
  };
  buttons.forEach((button, i) => button.addEventListener('click', () => select(i)));
  const updatePause = () => {
    pause.setAttribute('aria-pressed', String(paused));
    pause.textContent = paused ? 'Tiếp tục trình chiếu' : 'Tạm dừng trình chiếu';
    hero.classList.toggle('paused', paused);
    schedule();
  };
  pause.addEventListener('click', () => { paused = !paused; updatePause(); });
  preference.addEventListener('change', () => { paused = preference.matches; select(current); updatePause(); });
  document.addEventListener('visibilitychange', schedule);
  hero.addEventListener('mouseenter', schedule);
  hero.addEventListener('mouseleave', schedule);
  hero.addEventListener('focusin', schedule);
  hero.addEventListener('focusout', () => requestAnimationFrame(schedule));
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; schedule(); }).observe(hero);
  }
  const form = hero.querySelector('form');
  const dateString = date => {
    const local = new Date(date);
    local.setMinutes(local.getMinutes() - local.getTimezoneOffset());
    return local.toISOString().slice(0, 10);
  };
  const today = new Date();
  form.elements.start.min = form.elements.end.min = dateString(today);
  today.setDate(today.getDate() + 1);
  form.elements.start.value = dateString(today);
  today.setDate(today.getDate() + 2);
  form.elements.end.value = dateString(today);
  const syncDates = () => {
    const start = form.elements.start.value;
    form.elements.end.min = start;
    if (form.elements.end.value < start) form.elements.end.value = start;
    const days = (new Date(form.elements.end.value) - new Date(start)) / 86400000;
    form.elements.end.setCustomValidity(days > 13 ? 'Chuyến đi tối đa 14 ngày.' : '');
  };
  form.addEventListener('change', syncDates);
  syncDates();
  updatePause();
})();
