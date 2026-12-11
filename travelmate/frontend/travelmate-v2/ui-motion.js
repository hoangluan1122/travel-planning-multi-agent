/* Các màn trong (ngoài trang chủ): thẻ hiện dần khi cuộn tới, mức nhẹ. Chỉ là lớp trang trí:
   - chỉ gắn/bỏ class (ds-reveal, ds-in) và biến --ds-d trên phần tử đã có; không đổi nội dung, form, link, nút;
   - không chạy ở trang chủ (home-motion.js lo), khu quản trị, trợ lý chat, khi bật "giảm chuyển động" hay khi thiếu IntersectionObserver;
   - CSS chỉ ẩn khi <html> có .ds-motion, nên JS lỗi hoặc không chạy thì nội dung vẫn hiện đủ.
   Nội dung được vẽ bất đồng bộ (sau khi gọi API) nên theo dõi DOM bằng MutationObserver. Danh sách được vẽ lại
   (đổi tên, lọc…) sau khi trang đã mở thì phần đang nằm trong màn hình hiện ngay, không nháy lại. */
(() => {
  'use strict';
  const home = document.getElementById('home');
  if (home && home.classList.contains('visible')) return;
  if (!('IntersectionObserver' in window) || !('MutationObserver' in window)) return;
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const root = document.documentElement;
  const TARGETS = [
    '.tm-head', '.page-intro', '.large-form', '.form-aside', '.tm-empty',
    '.tm-trip-card', '.tm-day-card', '.tm-stop', '.api-grid > .api-card',
    '.tm-plan-card', '.tm-feature', '.tm-faq details', '.tm-doc > section',
    '.tm-identity', '.tm-account-card', '.tm-place-top', '.tm-auth', '.tm-search'
  ].join(',');
  // Khu vực không làm hiệu ứng: quản trị (ưu tiên rõ ràng), chat (log cuộn riêng), cột dính của lịch trình, thanh lưu dính.
  const SKIP = '.tm-chat, .tm-plan-side, .tm-edit, #tm-plan-account';
  const seen = new WeakSet();
  const born = performance.now();

  try {
    const io = new IntersectionObserver(entries => {
      for (const e of entries) if (e.isIntersecting) { e.target.classList.add('ds-in'); io.unobserve(e.target); }
    }, {rootMargin: '0px 0px -6% 0px', threshold: 0.08});

    const inView = el => { const r = el.getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0; };
    const scan = () => {
      const mains = document.querySelectorAll('main.expanded-view');
      let batch = 0;
      mains.forEach(main => {
        if (main.querySelector('.tm-admin-head')) return;
        main.querySelectorAll(TARGETS).forEach(el => {
          if (seen.has(el)) return;
          seen.add(el);
          if (el.closest(SKIP) || el.parentElement.closest('.ds-reveal')) return;
          const visible = inView(el);
          // Đã mở trang được một lúc mà phần tử mới lại nằm ngay trong màn hình (danh sách vẽ lại): hiện luôn.
          if (visible && performance.now() - born > 1500) return;
          el.classList.add('ds-reveal');
          if (visible) el.style.setProperty('--ds-d', `${Math.min(batch++, 6) * 60}ms`);
          io.observe(el);
        });
      });
    };

    let frame = 0;
    const queue = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; try { scan(); } catch (err) { stop(); } }); };
    const mo = new MutationObserver(queue);
    const stop = () => {
      mo.disconnect(); io.disconnect();
      root.classList.remove('ds-motion');
      document.querySelectorAll('.ds-reveal').forEach(el => el.classList.remove('ds-reveal'));
    };
    // Lưới an toàn: phần tử nào đã vào màn hình mà vì lý do gì chưa hiện sau 2.5s thì hiện luôn.
    const sweep = () => document.querySelectorAll('.ds-reveal:not(.ds-in)').forEach(el => { if (inView(el)) el.classList.add('ds-in'); });

    root.classList.add('ds-motion');
    scan();
    mo.observe(document.body, {childList: true, subtree: true});
    setInterval(sweep, 2500);
    // Khi in: hiện tất cả.
    addEventListener('beforeprint', () => document.querySelectorAll('.ds-reveal').forEach(el => el.classList.add('ds-in')));
  } catch (err) {
    root.classList.remove('ds-motion');
    document.querySelectorAll('.ds-reveal').forEach(el => el.classList.remove('ds-reveal'));
  }
})();
