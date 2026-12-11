/* Trang chủ: header hoà vào hero + tiện ích cho thanh tìm kiếm. Chạy cả khi bật "giảm chuyển động"
   (không có chuyển động nào ở đây). Chỉ chạy khi #home đang hiện, nên các màn khác giữ header cũ.
   Lỗi bất kỳ: gỡ class, header về dạng đặc như mọi trang. */
(() => {
  const home = document.getElementById('home');
  if (!home || !home.classList.contains('visible')) return;
  const body = document.body;
  try {
    /* Header trong suốt khi ở đầu trang, cuộn quá 40px thì thành nền kính trắng chữ tối. */
    body.classList.add('tm-home-hdr');
    let frame = 0;
    const sync = () => { frame = 0; body.classList.toggle('tm-home-solid', window.scrollY > 40); };
    window.addEventListener('scroll', () => { if (!frame) frame = requestAnimationFrame(sync); }, {passive: true});
    sync();
  } catch (err) {
    body.classList.remove('tm-home-hdr', 'tm-home-solid');
  }
  try {
    /* Thanh tìm kiếm: ngày đi từ hôm nay, ngày về không trước ngày đi (trình duyệt tự báo lỗi khi gửi);
       ô ngày/số người không bắt buộc, để trống thì không đưa lên địa chỉ. */
    const form = home.querySelector('.tm-quick');
    if (!form) return;
    const {start, end, people} = form.elements;
    if (!start || !end) return;
    const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    const today = d.toISOString().slice(0, 10);
    start.min = today;
    const link = () => { end.min = start.value || today; };
    link();
    start.addEventListener('change', () => { link(); if (start.value && end.value && end.value < start.value) end.value = start.value; });
    form.addEventListener('submit', () => {
      for (const el of [start, end, people]) if (el && !String(el.value).trim()) el.disabled = true;
      // Quay lại bằng nút Back (bfcache): bật lại ô để người dùng sửa tiếp.
      setTimeout(() => { for (const el of [start, end, people]) if (el) el.disabled = false; }, 0);
    });
  } catch (err) { /* form vẫn gửi bình thường */ }
})();

/* Trang chủ: hiệu ứng 3D + chuyển động. Chỉ là lớp phủ trang trí:
   - chỉ chạm phần tử trong <main id="home">, không đổi form/link/nút;
   - không chạy khi người dùng bật "giảm chuyển động" hoặc khi không ở trang chủ;
   - nội dung chỉ bị ẩn chờ hiện dần qua class do chính file này thêm (#home.tm-motion), lỗi thì gỡ class đó.
   Chỉ đổi transform/opacity (qua biến CSS), mọi cập nhật gom vào requestAnimationFrame. */
(() => {
  const home = document.getElementById('home');
  if (!home || !home.classList.contains('visible')) return;
  const mq = q => window.matchMedia && window.matchMedia(q).matches;
  if (mq('(prefers-reduced-motion: reduce)')) return;
  const finePointer = mq('(hover: hover) and (pointer: fine)');

  try {
    home.classList.add('tm-motion');
    reveal();
    liveWhenVisible();
    if (finePointer) { tiltCards(); heroParallax(); }
    pauseOffscreenHero();
  } catch (err) {
    home.classList.remove('tm-motion', 'tm-tilt');
    home.querySelector('.hero')?.classList.remove('tm-parallax');
    home.querySelectorAll('.tm-reveal').forEach(el => el.classList.remove('tm-reveal'));
  }

  /* 1b. Hoạt cảnh trong tranh (mây, chim, sương, nước) chỉ chạy khi thẻ đang trong màn hình. */
  function liveWhenVisible() {
    if (!('IntersectionObserver' in window)) return;
    const io = new IntersectionObserver(entries => {
      for (const e of entries) e.target.classList.toggle('is-live', e.isIntersecting);
    }, {rootMargin: '60px 0px'});
    home.querySelectorAll('.tm-dest').forEach(card => io.observe(card));
  }

  /* 1. Hiện dần khi cuộn tới (một lần). Chỉ ẩn khối còn nằm dưới màn hình lúc tải, nên phần đầu trang không nhấp nháy. */
  function reveal() {
    if (!('IntersectionObserver' in window)) return;
    const groups = [
      '.tm-section>.eyebrow', '.tm-section>h2', '.tm-dest-grid>.tm-dest', '.tm-feature-grid>.tm-feature',
      '.intro>.eyebrow', '.intro>h2', '.intro-bottom>p', '.steps>div',
      '.editorial>img', '.editorial>div>*', '.tm-cta>*'
    ];
    const fold = window.innerHeight * 0.92;
    const io = new IntersectionObserver(entries => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        show(e.target);
      }
    }, {rootMargin: '0px 0px -8% 0px', threshold: 0.12});
    const show = el => {
      io.unobserve(el);
      el.classList.add('is-in');
      // Xong thì gỡ hẳn class để hover/tilt dùng lại transition gốc.
      const ms = parseFloat(el.style.getPropertyValue('--rd')) || 0;
      setTimeout(() => { el.classList.remove('tm-reveal', 'is-in'); el.style.removeProperty('--rd'); }, ms + 900);
    };
    for (const sel of groups) {
      home.querySelectorAll(sel).forEach((el, i) => {
        if (el.getBoundingClientRect().top < fold) return;
        el.style.setProperty('--rd', `${Math.min(i, 6) * 70}ms`);
        el.classList.add('tm-reveal');
        io.observe(el);
      });
    }
    // Dùng bàn phím nhảy tới phần tử chưa hiện: hiện ngay.
    home.addEventListener('focusin', e => { const el = e.target.closest('.tm-reveal'); if (el) show(el); });
    window.addEventListener('beforeprint', () => home.querySelectorAll('.tm-reveal').forEach(show));
  }

  /* 2. Thẻ điểm đến nghiêng theo chuột, ánh sáng lướt, bóng đổ ngược hướng nghiêng, lớp tranh lệch theo chiều sâu. */
  function tiltCards() {
    const MAX = 8; // độ
    home.classList.add('tm-tilt');
    home.querySelectorAll('.tm-dest').forEach(card => {
      card.insertAdjacentHTML('afterbegin', '<span class="tm-dest-shadow" aria-hidden="true"></span>');
      card.insertAdjacentHTML('beforeend', '<span class="tm-dest-glare" aria-hidden="true"></span>');
      let rect = null, frame = 0, px = 0, py = 0;
      const paint = () => {
        frame = 0;
        card.style.setProperty('--px', px.toFixed(3));
        card.style.setProperty('--py', py.toFixed(3));
        card.style.setProperty('--rx', `${(-py * MAX).toFixed(2)}deg`);
        card.style.setProperty('--ry', `${(px * MAX).toFixed(2)}deg`);
      };
      card.addEventListener('pointerenter', e => {
        if (e.pointerType !== 'mouse') return;
        rect = card.getBoundingClientRect();
        card.classList.add('is-tilting');
      });
      card.addEventListener('pointermove', e => {
        if (e.pointerType !== 'mouse') return;
        if (!rect) { rect = card.getBoundingClientRect(); card.classList.add('is-tilting'); }
        px = Math.max(-1, Math.min(1, ((e.clientX - rect.left) / rect.width) * 2 - 1));
        py = Math.max(-1, Math.min(1, ((e.clientY - rect.top) / rect.height) * 2 - 1));
        if (!frame) frame = requestAnimationFrame(paint);
      });
      card.addEventListener('pointerleave', () => {
        rect = null; px = 0; py = 0;
        if (frame) cancelAnimationFrame(frame);
        paint();
        card.classList.remove('is-tilting');
      });
    });
    // Cuộn khi chuột đứng yên trên thẻ làm rect cũ sai: bỏ cache, lần di chuột sau đo lại.
    window.addEventListener('scroll', () => { home.querySelectorAll('.tm-dest.is-tilting').forEach(c => c.dispatchEvent(new PointerEvent('pointerleave'))); }, {passive: true});
  }

  /* 3. Hero: các lớp (ảnh, quầng nắng, ánh nước, hạt sáng xa/gần, sóng) lệch theo chuột và trôi khi cuộn,
     mỗi lớp một hệ số chiều sâu (--k trong CSS). Chữ chỉ trôi lên theo cuộn, số px làm tròn để chữ luôn nét. */
  function heroParallax() {
    const hero = home.querySelector('.hero');
    if (!hero || window.innerWidth <= 880) return;
    hero.classList.add('tm-parallax');
    let tx = 0, ty = 0, mx = 0, my = 0, frame = 0, heroH = hero.offsetHeight;
    const tick = () => {
      frame = 0;
      mx += (tx - mx) * 0.08; my += (ty - my) * 0.08;
      const y = Math.max(0, window.scrollY);
      const visible = y < heroH + 200;
      if (visible) {
        hero.style.setProperty('--hx', mx.toFixed(3));
        hero.style.setProperty('--hy', my.toFixed(3));
        hero.style.setProperty('--sy', Math.min(y * 0.012, 8).toFixed(2));
        hero.style.setProperty('--copy-y', `${-Math.round(Math.min(y * 0.12, 40))}px`);
      }
      if (visible && (Math.abs(tx - mx) > 0.002 || Math.abs(ty - my) > 0.002)) frame = requestAnimationFrame(tick);
    };
    const kick = () => { if (!frame) frame = requestAnimationFrame(tick); };
    hero.addEventListener('pointermove', e => {
      if (e.pointerType !== 'mouse') return;
      tx = (e.clientX / window.innerWidth) * 2 - 1;
      ty = (e.clientY / window.innerHeight) * 2 - 1;
      kick();
    });
    hero.addEventListener('pointerleave', () => { tx = 0; ty = 0; kick(); });
    window.addEventListener('scroll', kick, {passive: true});
    window.addEventListener('resize', () => {
      heroH = hero.offsetHeight;
      if (window.innerWidth <= 880) { hero.classList.remove('tm-parallax'); tx = ty = 0; }
      else hero.classList.add('tm-parallax');
      kick();
    }, {passive: true});
    kick();
  }

  /* 4. Ánh sáng trôi ở hero dừng khi hero ra khỏi màn hình. */
  function pauseOffscreenHero() {
    const photo = home.querySelector('.hero-photo');
    if (!photo || !('IntersectionObserver' in window)) return;
    new IntersectionObserver(([e]) => photo.classList.toggle('is-off', !e.isIntersecting)).observe(photo);
  }
})();
