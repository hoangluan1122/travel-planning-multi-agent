// Giờ mở cửa: đang mở hay đã đóng, tính lúc xem trang theo giờ Việt Nam (dùng ở integration.js; có test Node
// trong tests/test_open_hours.py).

/* openNow(opening_hours, at) -> {open, label, closes?, opens?, allDay?} at that moment, or null when the hours are
   missing or in a form not understood. closes/opens are "HH:MM" for callers that word it themselves. */
(function (root) {
  'use strict';
  // Đang mở cửa hay không, tính lúc xem trang theo giờ Việt Nam, từ giờ mở cửa OpenStreetMap. Chỉ hiểu các dạng
  // phổ biến ("24/7", "Mo-Su 07:00-22:00", "Mo-Fr 08:00-12:00,13:30-17:00; Sa off"); dạng khác thì không đoán.
  // shortcut: common opening_hours forms only (no PH, months, weeks, sunrise), upgrade to a full parser if needed.
  const DAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'];
  const openNow = (raw, now = new Date()) => {
    const text = String(raw || '').trim();
    if (!text) return null;
    if (/^24\/7$/.test(text)) return {open: true, label: 'Mở cửa 24/7', allDay: true};
    // Vietnam time whatever the viewer's clock: weekday 0-6 and minutes since midnight.
    const vn = new Date(now.getTime() + (now.getTimezoneOffset() + 420) * 60000);
    const today = vn.getDay(), minute = vn.getHours() * 60 + vn.getMinutes();
    const byDay = {};
    for (const rule of text.split(';').map(r => r.trim()).filter(Boolean)) {
      const m = rule.match(/^((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?(?:,(?:Mo|Tu|We|Th|Fr|Sa|Su)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?)*)?\s*(.*)$/);
      if (!m) return null;
      const days = new Set();
      for (const part of (m[1] || 'Mo-Su').split(',')) {
        const [a, b] = part.split('-').map(d => DAYS.indexOf(d));
        for (let d = a; ; d = (d + 1) % 7) { days.add(d); if (d === (b ?? a)) break; }
      }
      const times = m[2].trim();
      let ranges;
      if (/^(off|closed)$/i.test(times)) ranges = [];
      else {
        ranges = [];
        for (const span of times.split(',')) {
          const t = span.trim().match(/^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/);
          if (!t) return null;
          const from = +t[1] * 60 + +t[2], to = +t[3] * 60 + +t[4];
          ranges.push([from, to <= from ? to + 1440 : to]);  // 18:00-02:00 runs past midnight
        }
      }
      days.forEach(d => { byDay[d] = ranges; });  // a later rule replaces an earlier one for its days
    }
    const hhmm = m => `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
    const yesterday = (byDay[(today + 6) % 7] || []).filter(([, to]) => to > 1440).map(([, to]) => [0, to - 1440]);
    const ranges = [...yesterday, ...(byDay[today] || [])];
    const current = ranges.find(([from, to]) => minute >= from && minute < to);
    if (current) return {open: true, label: `Đang mở cửa · đóng lúc ${hhmm(current[1])}`, closes: hhmm(current[1])};
    const next = ranges.filter(([from]) => from > minute).sort((a, b) => a[0] - b[0])[0];
    if (byDay[today] === undefined && !yesterday.length) return null;  // the hours do not cover today
    return next ? {open: false, label: `Đã đóng cửa · mở lúc ${hhmm(next[0])}`, opens: hhmm(next[0])}
      : {open: false, label: 'Đã đóng cửa hôm nay'};
  };
  root.tmOpenNow = openNow;
  if (typeof module !== 'undefined') module.exports = openNow;
})(typeof window !== 'undefined' ? window : globalThis);
