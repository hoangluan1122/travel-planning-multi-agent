// Phần lõi của giao diện: gọi API và vẽ các màn hình chính.
// Cả trang là một file index.html; mỗi màn hình là một ?view= (create, loading, plan, day, explore,
// chat...). Mọi thứ nằm trong một hàm tự chạy (() => {...})() để không lộ biến ra ngoài; các hàm dùng chung
// được đưa ra window.tm cho features.js và site.js dùng.

/* Same-origin API integration. Provider credentials never enter the browser. */
(() => {
  'use strict';
  // Màn hình hiện tại lấy từ tham số ?view= trên địa chỉ.
  const params = new URLSearchParams(location.search);
  const route = params.get('view') || 'home';
  // Thoát ký tự HTML: mọi chữ từ máy chủ/người dùng phải qua esc() trước khi chèn vào trang, chống chèn mã
  // (XSS).
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  // Các hàm định dạng nhỏ: tiền, giờ (phút -> HH:MM), biểu tượng thời tiết, loại địa điểm, link bản đồ.
  const money = value => Number(value).toLocaleString('vi-VN') + ' ₫';  // never break between the number and ₫
  const time = value => `${String(Math.floor(value / 60)).padStart(2,'0')}:${String(value % 60).padStart(2,'0')}`;
  const wmo = code => code==null?null:code===0?'<svg class="tm-i" aria-hidden="true"><use href="#i-sun"></use></svg> Trời quang':code<=2?'<svg class="tm-i" aria-hidden="true"><use href="#i-cloud-sun"></use></svg> Ít mây':code===3?'<svg class="tm-i" aria-hidden="true"><use href="#i-cloud"></use></svg> Nhiều mây':code<=48?'<svg class="tm-i" aria-hidden="true"><use href="#i-fog"></use></svg> Sương mù':code<=57?'<svg class="tm-i" aria-hidden="true"><use href="#i-drizzle"></use></svg> Mưa phùn':code<=67?'<svg class="tm-i" aria-hidden="true"><use href="#i-rain"></use></svg> Mưa':code<=77?'<svg class="tm-i" aria-hidden="true"><use href="#i-snow"></use></svg> Tuyết':code<=82?'<svg class="tm-i" aria-hidden="true"><use href="#i-rain"></use></svg> Mưa rào':code<=86?'<svg class="tm-i" aria-hidden="true"><use href="#i-snow"></use></svg> Mưa tuyết':'<svg class="tm-i" aria-hidden="true"><use href="#i-storm"></use></svg> Dông';
  // Thời tiết của một ngày: dự báo nếu có; không thì thời tiết cùng kỳ các năm trước (ghi rõ là tham khảo);
  // không có cả hai thì nói rõ là chưa có dự báo (Open-Meteo chỉ dự báo 16 ngày tới).
  const dayWeather = (weather, date) => {
    const f = (weather?.days || []).find(x => x.date === date);
    if (f) return `<span class="tm-weather">${wmo(f.weather_code)}</span>`;
    const t = (weather?.typical || []).find(x => x.date === date);
    if (!t) return '<span class="tm-weather tm-weather-none" title="Open-Meteo chỉ dự báo 16 ngày tới">Chưa có dự báo</span>';
    const rain = t.rainy_years === 0 ? 'khô ráo' : t.rainy_years === t.years ? 'mưa' : `mưa ${t.rainy_years}/${t.years} năm`;
    const temp = t.temp_min_c != null && t.temp_max_c != null ? ` · ${t.temp_min_c}–${t.temp_max_c}°C` : '';
    // Ngắn để vừa thẻ ngày; giải thích đầy đủ nằm trong title (di chuột) và trong mục Lưu ý.
    return `<span class="tm-weather tm-weather-typical" title="Chưa có dự báo cho ngày này. Cùng ngày trong ${t.years} năm trước (Open-Meteo): ${t.rainy_years} năm có mưa. Chỉ để tham khảo, không phải dự báo.">Thường ${rain}${temp}</span>`;
  };
  const kinds = {museum:'Bảo tàng',tomb:'Lăng tẩm',temple:'Đền cổ',archaeological_site:'Di tích khảo cổ',castle:'Thành / cung điện',monument:'Tượng đài',memorial:'Đài tưởng niệm',gallery:'Phòng trưng bày',attraction:'Điểm tham quan',viewpoint:'Điểm ngắm cảnh',park:'Công viên',beach:'Bãi biển',restaurant:'Nhà hàng',cafe:'Quán cà phê',fast_food:'Đồ ăn nhanh',food_court:'Khu ẩm thực',hotel:'Khách sạn'};
  const kind = p => (p?.types||[]).map(t=>kinds[t]).find(Boolean)||'';
  const mapLink = p => p&&Number.isFinite(p.latitude)?`<a href="https://www.openstreetmap.org/?mlat=${p.latitude}&mlon=${p.longitude}#map=17/${p.latitude}/${p.longitude}" target="_blank" rel="noopener noreferrer">Xem trên bản đồ&nbsp;↗</a>`:'';
  const levels = {free:'Miễn phí',inexpensive:'₫ · bình dân',moderate:'₫₫ · vừa phải',expensive:'₫₫₫ · cao',very_expensive:'₫₫₫₫ · rất cao'};
  // Chỉ cho phép ảnh https hoặc ảnh qua máy chủ (/api/v1/places/photo).
  const safeUrl = u => /^(https:\/\/|\/api\/v1\/places\/photo\?)/.test(u||'') ? u : '';
  // An illustration is a photo of what a place serves (a dish), not of the place: it says so on the image.
  const photo = (p, cls='api-photo') => p?.photo && safeUrl(p.photo.url) ? `<figure class="${cls}${p.photo.illustration?' tm-illustration':''}"><img src="${esc(safeUrl(p.photo.url))}" alt="${esc(p.photo.illustration?p.photo.attribution:p.name)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.closest('figure').remove()">${p.photo.illustration?'<span class="tm-photo-badge">Ảnh minh hoạ</span>':''}<figcaption>${p.photo.source_url&&/^https:\/\//.test(p.photo.source_url)?`<a href="${esc(p.photo.source_url)}" target="_blank" rel="noopener noreferrer">${esc(p.photo.attribution)}</a>`:esc(p.photo.attribution)}</figcaption></figure>` : '';
  const vnd = v => Number(v).toLocaleString('vi-VN') + ' ₫';
  // Giá của một địa điểm: giá vé có nguồn, khoảng giá, hoặc mức giá.
  const price = p => {
    if (p?.estimated_visit_cost_vnd != null) return `Giá tham khảo: ${vnd(p.estimated_visit_cost_vnd)}`;
    const t = p?.ticket;
    if (t) return `${t.label}: ${t.adult_vnd != null ? (Number(t.adult_vnd) === 0 ? 'miễn phí' : vnd(t.adult_vnd) + '/người lớn') : `${vnd(t.low_vnd ?? t.high_vnd)} – ${vnd(t.high_vnd ?? t.low_vnd)}`}${t.note ? ' · ' + t.note : ''}`;
    const r = p?.price_range, lo = r?.low_vnd, hi = r?.high_vnd;
    const range = lo != null || hi != null ? (lo != null && hi != null ? `${vnd(lo)} – ${vnd(hi)}` : vnd(lo ?? hi)) + '/người' : '';
    const level = p?.price_level ? levels[p.price_level] : '';
    return range || level ? `Giá: ${[range, level].filter(Boolean).join(' · ')}` : 'Chưa có giá tham khảo';
  };
  const ticketSource = p => p?.ticket?.sources?.length ? `<p class="api-meta">Nguồn giá vé: ${p.ticket.sources.filter(u=>/^https:\/\//.test(u)).map(u=>`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(new URL(u).hostname.replace(/^www\./,''))}</a>`).join(', ')} · kiểm tra ${esc(p.ticket.checked)} · giá có thể thay đổi</p>` : '';
  const stars = p => p?.rating != null ? `<span class="api-rating">★ ${Number(p.rating).toFixed(1)}${p.rating_count?` (${Number(p.rating_count).toLocaleString('vi-VN')} đánh giá)`:''}</span>` : '';
  const hours = (p, badge = openBadge(p)) => p?.opening_hours_raw ? `${badge}<details class="api-hours"><summary>Giờ mở cửa</summary><p>${p.opening_hours_raw.split('; ').map(esc).join('<br>')}</p></details>` : '';
  const placeLinks = p => [p?.maps_url&&/^https:\/\//.test(p.maps_url)?`<a href="${esc(p.maps_url)}" target="_blank" rel="noopener noreferrer">Google Maps&nbsp;↗</a>`:mapLink(p), p?.website_url&&/^https:\/\//.test(p.website_url)?`<a href="${esc(p.website_url)}" target="_blank" rel="noopener noreferrer">Website&nbsp;↗</a>`:''].filter(Boolean).join(' · ');
  const nextDay = d => {const x=new Date(d+'T00:00:00Z');x.setUTCDate(x.getUTCDate()+1);return x.toISOString().slice(0,10)};
  // Khoảng trống >= 60 phút (đã trừ thời gian đi) hiện ngay trên lịch kèm lý do.
  const freeNote = (result, day, k) => {
    const next = day.activities[k + 1], f = next && (result.free_time || []).find(x => x.date === day.date && x.end_minute === next.start_minute);
    return f ? `<li class="tm-free"><time>${time(f.start_minute)}–${time(f.end_minute)}</time><span>${esc(f.reason)}</span></li>` : '';
  };
  // Booking: đúng ngày nhận phòng (ngày đi), trả phòng (ngày về, như số đêm trong phần chi phí) và số người.
  // Không có p: tìm chung theo điểm đến, cho lúc chưa tìm được nơi ở nào.
  const bookingLink = (p, request) => `https://www.booking.com/searchresults.html?${new URLSearchParams({ss:p?`${p.name}, ${request.destination}`:request.destination,checkin:request.start_date,checkout:request.end_date>request.start_date?request.end_date:nextDay(request.start_date),group_adults:String(request.travelers),no_rooms:'1',lang:'vi'})}`;
  const stayKinds = {hotel:'Khách sạn',guest_house:'Nhà khách',hostel:'Hostel',motel:'Nhà nghỉ (motel)',resort:'Resort',apartment:'Căn hộ',camp_site:'Khu cắm trại'};
  const notSights = new Set(['restaurant','cafe','fast_food','food_court','bar','pub',...Object.keys(stayKinds)]);
  const meters = (a, b) => {const r=Math.PI/180, x=Math.sin((b.latitude-a.latitude)*r/2)**2+Math.cos(a.latitude*r)*Math.cos(b.latitude*r)*Math.sin((b.longitude-a.longitude)*r/2)**2; return 12742000*Math.asin(Math.min(1,Math.sqrt(x)))};
  // Dưới 1 km: mét, làm tròn 50 m; tới 10 km: một số lẻ; xa hơn: số km tròn.
  const distanceText = m => m < 1000 ? `${Math.max(50, Math.round(m/50)*50)}\u00a0m` : `${(m < 10000 ? Math.round(m/100)/10 : Math.round(m/1000)).toLocaleString('vi-VN')}\u00a0km`;
  const levelStyle = {inexpensive:'budget',moderate:'mid',expensive:'high',very_expensive:'high'};
  const hasPrice = p => p?.price_level || p?.price_range?.low_vnd != null || p?.price_range?.high_vnd != null;
  // Mục 'Nơi ở gợi ý' ở cuối trang lịch trình: chỉ thông tin có trong dữ liệu; trường nào nguồn không ghi thì không hiện.
  const stays = (items, request, result = {}) => {
    const intro = '<p class="api-meta">Nơi ở lấy từ OpenStreetMap (dữ liệu cộng đồng). Giá thật xem qua nút “Xem giá phòng” theo đúng ngày và số người của chuyến; khoảng giá trong thẻ chỉ là ước tính tham khảo.</p>';
    const out = a => `<a class="button outline" href="${esc(a)}" target="_blank" rel="noopener noreferrer">`;
    if (!items?.length) return `<section class="tm-stays"><h2 class="tm-section-title">Nơi ở gợi ý</h2><div class="tm-stays-empty"><p><strong>Chưa tìm được nơi ở gợi ý cho điểm đến này.</strong> Bạn vẫn có thể tự tìm phòng theo đúng ngày và số người của chuyến.</p>${out(bookingLink(null, request))}Tìm phòng ở ${esc(request.destination)}&nbsp;↗</a></div></section>`;
    const style = result.budget?.travel_style || request.travel_style || 'mid';
    // Giá phòng tham khảo theo mức chi tiêu: dòng Lưu trú của phần chi phí = giá/phòng/đêm × số phòng × số đêm.
    const ref = (result.budget?.lines || []).find(l => l.category === 'lodging' && l.kind === 'reference');
    const units = Math.ceil(request.travelers / 2) * Math.round((new Date(request.end_date) - new Date(request.start_date)) / 864e5);
    const refText = ref && units > 0 ? `Khoảng ${money(Math.round(ref.low_vnd/units))} – ${money(Math.round(ref.high_vnd/units))}/phòng/đêm theo mức ${esc((styles[style]||'').toLowerCase())} — ước tính tham khảo, chưa phải giá thật của nơi này. Bấm “Xem giá phòng” để xem giá đúng ngày.` : '';
    const day1 = result.draft?.days?.[0]?.activities || [];
    const sight = day1.map(a => (result.places || []).find(x => x.id === a.place_id)).find(x => x && Number.isFinite(x.latitude) && !(x.types || []).some(t => notSights.has(t)));
    const sorted = [...items].sort((a, b) => (!!a.nearby - !!b.nearby) || ((a.distance_m ?? Infinity) - (b.distance_m ?? Infinity)));
    const known = sorted.filter(p => p.distance_m != null);
    const card = p => {
      const label = (p.types || []).map(t => stayKinds[t]).find(Boolean);
      const away = sight && Number.isFinite(p.latitude) ? meters(p, sight) : null;
      const reason = p.rank_note || (known.length > 1 && p === known[0] && !p.nearby ? 'Gần trung tâm nhất trong danh sách'
        : p.distance_m != null && p.distance_m <= 1000 ? `Cách trung tâm ${distanceText(p.distance_m)}, tiện đi bộ`
        : away != null && away <= 1500 ? `Gần ${sight.name}, điểm tham quan đầu tiên của ngày 1`
        : p.price_level && levelStyle[p.price_level] === style ? `Mức giá hợp với mức chi tiêu ${(styles[style]||'').toLowerCase()} của chuyến` : '');
      const facts = [
        p.distance_m != null ? `Cách trung tâm khoảng ${distanceText(p.distance_m)}` : '',
        away != null ? `Cách ${esc(sight.name)} khoảng ${distanceText(away)}` : '',
        p.nearby ? 'Ở xa trung tâm hơn, ngoài khu vực tìm ban đầu' : '',
        p.area ? `Khu vực: ${esc(p.area)}` : '',
        p.wifi === true ? 'Có wifi' : p.wifi === false ? 'Không có wifi' : '',
        p.wheelchair === 'yes' ? 'Có lối đi cho xe lăn' : p.wheelchair === 'limited' ? 'Lối đi cho xe lăn hạn chế' : p.wheelchair === 'no' ? 'Không có lối đi cho xe lăn' : '',
      ].filter(Boolean);
      const map = p.maps_url && /^https:\/\//.test(p.maps_url) ? p.maps_url : Number.isFinite(p.latitude) ? `https://www.openstreetmap.org/?mlat=${p.latitude}&mlon=${p.longitude}#map=17/${p.latitude}/${p.longitude}` : '';
      const site = p.website_url && /^https:\/\//.test(p.website_url) ? p.website_url : '';
      return `<article class="api-card tm-stay">${photo(p)}<div class="tm-stay-tags">${label ? `<span class="tm-stay-kind">${label}</span>` : ''}${p.stars ? `<span class="tm-stay-stars" title="Hạng sao theo OpenStreetMap">${'★'.repeat(Math.floor(p.stars))} ${String(p.stars).replace('.', ',')} sao</span>` : ''}</div><h3>${esc(p.name)}</h3>${stars(p)}${reason ? `<p class="tm-stay-why">${esc(reason)}</p>` : ''}${facts.length ? `<ul class="tm-stay-facts">${facts.map(f => `<li>${f}</li>`).join('')}</ul>` : ''}${p.address ? `<p class="api-meta tm-stay-address">${esc(p.address)}</p>` : ''}${hasPrice(p) ? `<p class="tm-stay-price">${esc(price(p))}</p>` : refText ? `<p class="tm-stay-price tm-stay-estimate">${refText}</p>` : ''}<div class="tm-stay-actions"><a class="button dark tm-stay-book" href="${esc(bookingLink(p, request))}" target="_blank" rel="noopener noreferrer">Xem giá phòng&nbsp;↗</a>${map ? `${out(map)}Xem trên bản đồ&nbsp;↗</a>` : ''}${site ? `${out(site)}Website&nbsp;↗</a>` : ''}</div></article>`;
    };
    return `<section class="tm-stays"><h2 class="tm-section-title">Nơi ở gợi ý</h2>${intro}${known.length ? '<p class="api-meta tm-stays-order">Sắp xếp theo khoảng cách tới trung tâm, gần nhất trước.</p>' : ''}<div class="api-grid">${sorted.map(card).join('')}</div></section>`;
  };
  const agentLabels = {places:'Tìm địa điểm chung',place_search:'Tìm theo nhu cầu',weather:'Thời tiết',recommendation:'Xếp hạng',itinerary:'Xếp lịch',budget:'Chi phí'};
  const outcomeLabels = {ok:'tìm thấy',no_results:'không thấy',failed:'lỗi nguồn'};
  // Hai mục mở rộng: 'Agent đã lên kế hoạch thế nào' và 'Agent tự kiểm tra'.
  // Lượt tìm không ra kết quả không hiện từ khoá (người dùng tưởng lịch có “biển” ở Huế): chỉ đếm và ghi đã bỏ qua.
  const planningTrace = t => !t ? '' : `<details class="api-card"><summary><strong>Agent đã lên kế hoạch thế nào</strong> · ${t.planner==='llm'?'Planning Agent (LLM)':'kế hoạch mặc định'} · ${t.rounds.length} vòng</summary>${t.rounds.map(r=>{const seen=s=>r.observations.find(x=>x.subtask_id===s.id),shown=r.plan.subtasks.filter(s=>seen(s)?.outcome!=='no_results'),skipped=r.plan.subtasks.length-shown.length;return `<h4>Vòng ${r.round}</h4>${r.note?`<p class="api-meta">${esc(r.note)}</p>`:''}<ol>${shown.map(s=>{const o=seen(s);return `<li><strong>${esc(agentLabels[s.agent]||s.agent)}</strong>${s.inputs?.keyword?` · ${esc(s.inputs.category||'')} “${esc(s.inputs.keyword)}”`:''} — ${esc(s.goal)}${o?` <em>(${esc(outcomeLabels[o.outcome]||o.outcome)}${o.count?`, ${o.count} nơi`:''})</em>`:''}</li>`}).join('')}</ol>${skipped?`<p class="api-meta tm-skipped-searches">${skipped} lượt tìm không tìm thấy, đã bỏ qua.</p>`:''}`}).join('')}${t.rounds.length>1?'<p class="api-meta">Vòng sau được lập lại vì có lượt tìm không ra kết quả.</p>':''}</details>`;
  const selfCheck = r => { if(!r) return ''; const chosen = r.rounds.find(x=>x.round===r.chosen_round) || r.rounds[r.rounds.length-1]; const failed = chosen.checks.filter(c=>!c.passed).length; return `<details class="api-card"${failed?' open':''}><summary><strong>Agent tự kiểm tra</strong> · ${failed?`còn ${failed} điểm chưa đạt`:'đạt mọi tiêu chí'}${r.revisions?` · đã tự sửa ${r.revisions} lần`:''}</summary><ul>${chosen.checks.map(c=>`<li>${c.passed?'<svg class="tm-i" aria-hidden="true"><use href="#i-check"></use></svg>':'<svg class="tm-i" aria-hidden="true"><use href="#i-alert"></use></svg>'} <strong>${esc(c.label)}</strong> — ${esc(c.detail)}</li>`).join('')||'<li>Không có tiêu chí nào áp dụng cho chuyến này.</li>'}</ul>${r.rounds.length>1?`<p class="api-meta tm-check-history">Đã kiểm tra ${r.rounds.length} bản nháp; lịch bạn đang xem là bản ${r.chosen_round} (ít lỗi nhất), kết quả ở trên là của bản này. ${r.rounds.map(x=>`Bản ${x.round}${x.round===r.chosen_round?' (đang dùng)':' (không dùng)'}: ${x.checks.filter(c=>!c.passed).length} lỗi`).join(' · ')}.</p>`:''}</details>`; };
  // Đọc/ghi sessionStorage (bộ nhớ của tab), bỏ qua lỗi khi trình duyệt chặn.
  const read = (key, fallback) => {try {return JSON.parse(sessionStorage.getItem(key)) ?? fallback} catch {return fallback}};
  const save = (key, value) => sessionStorage.setItem(key, JSON.stringify(value));
  const link = (view, text, cls = 'button outline') => `<a class="${cls}" href="?view=${view}">${text}</a>`;
  const fmtDate = d => d ? new Date(d + 'T00:00:00').toLocaleDateString('vi-VN', {weekday: 'short', day: '2-digit', month: '2-digit', year: 'numeric'}) : '';
  const dateRange = (a, b) => a === b ? fmtDate(a) : `${fmtDate(a)} → ${fmtDate(b)}`;
  const dev = params.has('dev') || (() => {try {return !!localStorage.getItem('tm-dev')} catch {return false}})();
  // One look for every "nothing here yet" and "sign in first" screen.
  const emptyState = (icon, title, text, actions = '') => `<div class="tm-empty"><span class="tm-empty-ico" aria-hidden="true">${icon}</span><h2>${title}</h2><p>${text}</p>${actions ? `<div class="api-actions">${actions}</div>` : ''}</div>`;
  const head = (eyebrow, title, text = '', actions = '') => `<div class="tm-head"><div class="eyebrow">${eyebrow}</div><h1>${title}</h1>${text ? `<p>${text}</p>` : ''}${actions ? `<div class="api-actions">${actions}</div>` : ''}</div>`;
  // In-page replacements for confirm()/prompt()/alert(): resolves to true, the typed text, or null when cancelled.
  // Hộp thoại trong trang thay cho confirm()/prompt() của trình duyệt.
  const dialog = ({title, text = '', input = null, ok = 'Đồng ý', danger = false}) => new Promise(resolve => {
    const d = document.createElement('dialog');
    d.className = 'tm-dialog';
    d.innerHTML = `<form method="dialog"><h3>${esc(title)}</h3>${text ? `<p>${esc(text)}</p>` : ''}${input ? `<label class="field">${esc(input.label)}<input name="value" value="${esc(input.value || '')}" maxlength="${input.max || 120}" required autocomplete="off"></label>` : ''}<div class="tm-row"><button class="button ${danger ? 'danger' : 'dark'}" value="ok">${esc(ok)}</button><button class="button outline" value="cancel" formnovalidate>Huỷ</button></div></form>`;
    document.body.append(d);
    d.addEventListener('close', () => {const value = d.returnValue === 'ok' ? (input ? d.querySelector('input').value.trim() : true) : null; d.remove(); resolve(value)});
    d.showModal();
  });
  const notify = text => window.tmToast ? window.tmToast(text) : alert(text);
  const loginGate = (text, next = location.search) => emptyState('<svg class="tm-i" aria-hidden="true"><use href="#i-lock"></use></svg>', 'Đăng nhập để tiếp tục.', text, link('login&next=' + encodeURIComponent(next), 'Đăng nhập', 'button dark') + link('signup&next=' + encodeURIComponent(next), 'Tạo tài khoản'));
  const style = document.createElement('style');
  style.textContent = '.api-photo{margin:-24px -24px 16px;overflow:hidden;border-radius:20px 20px 0 0}.api-photo img{display:block;width:100%;height:220px;object-fit:cover}.api-photo figcaption{font-size:11px;color:#667;padding:6px 24px 0}.api-thumb{margin:-24px -24px 12px;overflow:hidden;border-radius:20px 20px 0 0}.api-thumb img{display:block;width:100%;height:140px;object-fit:cover}.api-thumb figcaption{display:none}.api-rating{color:#b26a00;font-weight:600}.api-hours summary{cursor:pointer}.api-banner{padding:12px 5%;background:#eef1ff;font-size:13px}.api-banner input{max-width:240px;padding:8px}.api-card{padding:24px;margin:16px 0;border:1px solid #e1e5ee;border-radius:20px;background:white;overflow-wrap:anywhere}.api-actions{display:flex;gap:12px;flex-wrap:wrap}.api-warning{padding:16px;background:#fff5dc;border-radius:12px;margin:12px 0}.api-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}.api-error{color:#a32424}.api-card h3{margin:12px 0}.api-card p{margin:12px 0}.api-meta{color:#647084;font-size:13px}.api-banner summary{cursor:pointer}';
  style.textContent += '.chat-log{display:flex;flex-direction:column;gap:12px;max-height:60vh;overflow:auto;padding:8px 0;margin:16px 0}.chat-msg{max-width:min(760px,92%);padding:14px 18px;border-radius:18px}.chat-msg p{margin:4px 0}.chat-msg.user{align-self:flex-end;background:#16302b;color:#fff}.chat-msg.bot{align-self:flex-start;background:#f3f1ea}.chat-agent{display:inline-block;font-size:12px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;background:#16302b;color:#fff;border-radius:999px;padding:3px 10px;margin-bottom:4px}.chat-form{display:flex;gap:8px}.chat-form input{flex:1;padding:12px 16px;border-radius:999px;border:1px solid #ccc;font:inherit}.chat-places{margin-top:10px}.chat-place h4{margin:4px 0}';
  style.textContent += '.tm-verdict{padding:10px 14px;border-radius:12px;font-weight:600}.tm-bar{position:relative;display:flex;height:18px;border-radius:9px;background:#eef0f4;overflow:visible;margin:16px 0}.tm-bar span{display:block;height:100%}.tm-bar span:first-child{border-radius:9px 0 0 9px}.tm-bar b{position:absolute;top:-5px;bottom:-5px;width:2px;background:#111}.tm-budget-table{width:100%;border-collapse:collapse;font-size:14px}.tm-budget-table td{padding:8px 6px;border-top:1px solid #eef0f4;vertical-align:top}.tm-budget-table td:nth-child(2){white-space:nowrap;font-weight:600}.tm-budget-table i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:8px}';
  document.head.prepend(style);  // before the stylesheets, so theme.css can restyle it
  // Thanh báo khi máy chủ không phản hồi.
  const banner = document.createElement('div');
  banner.className = 'api-banner';
  banner.innerHTML = '<span id="api-health" role="status"></span><details><summary>Cấu hình kết nối</summary><label>Token truy cập backend (nếu được yêu cầu) <input type="password" id="api-token" autocomplete="off"></label><button id="token-save" type="button">Áp dụng</button><small> Token được lưu trên trình duyệt này (mọi tab). Dán đúng giá trị TRAVELMATE_API_TOKEN, không nhập API key Gemini tại đây.</small></details>';
  banner.hidden = true;
  document.querySelector('header').after(banner);
  banner.querySelector('details').hidden = !dev;
  // Accept a pasted .env line or a quoted value; keep the token for every tab on this browser.
  // Token vận hành (chế độ ?dev): dán được cả dòng TRAVELMATE_API_TOKEN=... từ file .env.
  const cleanToken = value => value.trim().replace(/^TRAVELMATE_API_TOKEN\s*=\s*/i,'').replace(/^["']+|["']+$/g,'').trim();
  const readToken = () => {try {return JSON.parse(localStorage.getItem('tm-token')) || read('tm-token','')} catch {return read('tm-token','')}};
  const tokenInput = document.querySelector('#api-token');
  tokenInput.value = readToken();
  const applyToken = () => {
    const token = cleanToken(tokenInput.value);
    tokenInput.value = token;
    try {localStorage.setItem('tm-token', JSON.stringify(token))} catch {}
    save('tm-token', token);
    document.querySelector('#api-health').textContent = token ? `Đã lưu token (${token.length} ký tự). Bạn có thể thử lại yêu cầu.` : 'Đã xoá token.';
  };
  document.querySelector('#token-save').onclick = applyToken;
  tokenInput.addEventListener('change', applyToken);
  tokenInput.addEventListener('keydown', e => {if(e.key==='Enter'){e.preventDefault();applyToken()}});
  const credit = document.querySelector('#tm-credit');
  // Hỏi /health một lần khi mở trang để biết chế độ chạy và có cần đăng nhập không.
  const health = fetch('/health').then(r => {if (!r.ok) throw Error(); return r.json()}).then(h => {
    banner.hidden = h.mode !== 'demo' && !dev;
    document.querySelector('#api-health').textContent = h.mode === 'demo' ? 'Chế độ demo: dữ liệu giả lập, không phải địa điểm thật.'
      : `Backend đã kết nối · ${h.place_provider === 'open_data' ? 'OpenStreetMap + Open-Meteo' : 'Google Places'} · ${(h.agent_engine || 'maf').toUpperCase()}${h.token_required ? ' · yêu cầu đăng nhập hoặc token' : ''}`;
    if (credit && h.mode === 'demo') credit.textContent = 'Chế độ demo: địa điểm và thời tiết là dữ liệu giả lập.';
    else if (credit && h.place_provider !== 'open_data') credit.textContent = 'Dữ liệu địa điểm: Google Places.';
    return h;
  }).catch(() => {banner.hidden = false; document.querySelector('#api-health').textContent = 'Không kết nối được máy chủ TravelMate. Hãy thử tải lại trang sau ít phút.'; return null});
  // True when the server only answers signed-in users and this visitor is not signed in.
  const needsLogin = async () => {const h = await health; return !!(h && h.token_required && !session()?.user && !readToken())};

  // The session token lives in an HttpOnly cookie the page cannot read; only the profile is kept here.
  const session = () => {try {const s=JSON.parse(localStorage.getItem('tm-session'));if(s?.token){delete s.token;localStorage.setItem('tm-session',JSON.stringify(s))}return s?.user?s:null} catch {return null}};
  // Hàm gọi API dùng chung. Luôn gửi header X-Requested-With (chống CSRF); phiên đăng nhập đi kèm bằng
  // cookie. Lỗi được ném ra kèm mã HTTP và mã job (nếu có) để nơi gọi xử lý.
  async function api(path, data, signal, method='POST') {
    const headers = {'Content-Type':'application/json','X-Requested-With':'travelmate'};
    // A signed-in user's session unlocks the API; otherwise the operator token, if any.
    const token = readToken();  // operator token, if any; the signed-in session rides on the cookie
    if(token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(path,{method,headers,body:method==='GET'||method==='DELETE'?undefined:JSON.stringify(data??{}),signal});
    const body = await response.json().catch(()=>({}));
    if (!response.ok) {
      if(response.status===401){
        if(path.startsWith('/api/v1/auth/'))throw Error(body.detail||'Email hoặc mật khẩu không đúng.');
        const expired=!!session()?.user;
        if(expired)localStorage.removeItem('tm-session');
        if(dev){banner.hidden=false;banner.querySelector('details').open=true}
        throw Object.assign(Error(expired?'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.':'Bạn cần đăng nhập để dùng chức năng này.'),{auth:true});
      }
      if(response.status===422) throw Error((Array.isArray(body.detail)?[...new Set(body.detail.map(e=>e.msg))].join(' '):'Kiểm tra lại biểu mẫu.'));
      // Some errors carry an object detail ({message, job_id}: a plan already running).
      const detail=body.detail&&typeof body.detail==='object'&&!Array.isArray(body.detail)?body.detail:null;
      throw Object.assign(Error(response.status===504?'Quá thời gian xử lý. Vui lòng thử lại.':detail?.message || body.detail || `Máy chủ báo lỗi ${response.status}. Vui lòng thử lại.`),{status:response.status,jobId:detail?.job_id});
    }
    return body;
  }
  // Thay nội dung màn hình hiện tại và cập nhật tiêu đề tab.
  function render(content) {
    document.querySelectorAll('main.view').forEach(e=>e.classList.remove('visible'));
    let main=document.querySelector('#connected-view');
    if(!main){main=document.createElement('main');main.id='connected-view';const footer=document.querySelector('.tm-footer');footer?footer.before(main):document.body.append(main)}
    main.className='view visible expanded-view';main.innerHTML=`<div class="page-shell">${content}</div>`;
    const title=window.travelmateRoutes?.[route];if(title)document.title=`${title} — TravelMate`;
    return main;
  }
  // Lịch trình đã tạo trong tab này (sessionStorage), và lịch đang xem.
  const records = () => read('tm-plans',[]);
  const current = () => records().find(p=>p.result.request_id===(params.get('id')||read('tm-current','')));
  // Chia sẻ các hàm cho features.js và site.js.
  window.tm = {api, render, esc, money, stays, time, wmo, kind, photo, price, stars, hours, placeLinks, ticketSource, mapLink, link, read, save, records, session, route, params, fmtDate, dateRange, emptyState, head, loginGate, needsLogin, health, dialog, notify};
  // --- Bản đồ của một ngày: điểm đánh số, đường đi thật (OSRM qua máy chủ), quãng đường từng chặng ---
  // Leaflet loads only on a day page, pinned with integrity hashes; without it the timeline still works.
  const loadLeaflet = () => window.L ? Promise.resolve(window.L) : new Promise((resolve, reject) => {
    const css = Object.assign(document.createElement('link'), {rel: 'stylesheet', href: 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css', integrity: 'sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=', crossOrigin: ''});
    const js = Object.assign(document.createElement('script'), {src: 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js', integrity: 'sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=', crossOrigin: ''});
    js.onload = () => resolve(window.L); js.onerror = reject;
    document.head.append(css, js);
  });
  const km = m => m >= 1000 ? `${(m / 1000).toLocaleString('vi-VN', {maximumFractionDigits: 1})} km` : `${Math.round(m)} m`;
  const mins = s => s >= 3600 ? `${Math.floor(s / 3600)} giờ ${Math.round(s % 3600 / 60)} phút` : `${Math.max(1, Math.round(s / 60))} phút`;
  const dayMap = async stops => {
    const box = document.getElementById('tm-day-map'), summary = document.getElementById('tm-route-summary');
    const points = stops.filter(p => p && Number.isFinite(p.latitude) && Number.isFinite(p.longitude));
    if (!box) return;
    if (!points.length) { box.closest('section').remove(); return; }
    // Distance and time between two stops, shown in the timeline between them.
    // Two stops at the same spot (a café inside a sight) are "next door", not a 0 m drive.
    const legNote = (leg, road) => leg.distance_m < 50 ? 'Ngay cạnh, đi bộ'
      : `${road ? '' : '~'}${km(leg.distance_m)}${road ? ` · ${mins(leg.duration_s)} đi xe` : ' đường chim bay'}`;
    let route = null;
    if (points.length > 1) {
      try { route = await api('/api/v1/route', {stops: points.map(p => ({latitude: p.latitude, longitude: p.longitude}))}); } catch { route = null; }
    }
    if (route) {
      const road = route.source === 'road';
      summary.textContent = road
        ? `${points.length} điểm · ${km(route.distance_m)} đường bộ · khoảng ${mins(route.duration_s)} đi xe (chưa tính kẹt xe)`
        : `${points.length} điểm · khoảng ${km(route.distance_m)} theo đường chim bay (chưa lấy được đường bộ)`;
      const items = [...document.querySelectorAll('.tm-timeline > .tm-stop')];
      let leg = 0;
      stops.forEach((p, i) => {
        if (!points.includes(p) || i === stops.length - 1) return;
        if (!points.includes(stops[i + 1]) || !route.legs[leg]) return;
        items[i].insertAdjacentHTML('afterend', `<li class="tm-leg" aria-label="Đi tới điểm tiếp theo">${esc(legNote(route.legs[leg], road))}</li>`);
        leg += 1;
      });
    } else summary.textContent = points.length > 1 ? 'Chưa lấy được đường đi; bản đồ chỉ đánh dấu các điểm.' : '1 điểm trong ngày.';
    try {
      const L = await loadLeaflet();
      const map = L.map(box, {scrollWheelZoom: false});
      L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
      const line = route ? L.polyline(route.line, {color: '#0E7C7B', weight: 5, opacity: .85, dashArray: route.source === 'road' ? null : '8 8'}).addTo(map) : null;
      points.forEach((p, i) => {
        const meal = (p.types || []).some(x => ['restaurant','cafe','fast_food','food_court','bar','pub','bakery','ice_cream'].includes(x));
        L.marker([p.latitude, p.longitude], {title: p.name, icon: L.divIcon({className: `tm-pin${meal ? ' tm-pin-meal' : ''}`, html: `<span>${i + 1}</span>`, iconSize: [30, 30], iconAnchor: [15, 15]})})
          .addTo(map).bindPopup(`<b>${esc(p.name)}</b>${p.address ? `<br>${esc(p.address)}` : ''}`);
      });
      const bounds = line ? line.getBounds() : L.latLngBounds(points.map(p => [p.latitude, p.longitude]));
      points.length > 1 || line ? map.fitBounds(bounds.pad(0.12)) : map.setView([points[0].latitude, points[0].longitude], 15);
    } catch { box.remove(); if (!route) summary.textContent = 'Không tải được bản đồ.'; }
  };
  // "Đang mở cửa · đóng lúc 22:00" from the place's OpenStreetMap hours, worked out when the page is viewed.
  const openBadge = p => { const s = window.tmOpenNow?.(p?.opening_hours_raw); return s ? `<p class="tm-open ${s.open ? 'is-open' : 'is-closed'}">${esc(s.label)}</p>` : ''; };
  // In a plan, what matters is the planned arrival (that day, that time in Vietnam), not the moment of viewing.
  const plannedBadge = (p, date, minute) => {
    const at = new Date(`${date}T${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}:00+07:00`);
    const s = window.tmOpenNow?.(p?.opening_hours_raw, at);
    if (!s) return '';
    const text = s.allDay ? 'Mở cửa 24/7' : s.open ? `Mở cửa lúc bạn đến · đóng lúc ${s.closes}`
      : s.opens ? `Chưa mở cửa lúc bạn đến · mở lúc ${s.opens}` : 'Đóng cửa ngày này';
    return `<p class="tm-open ${s.open ? 'is-open' : 'is-closed'}">${esc(text)}</p>`;
  };
  const warnings = (items, open = false) => { const list = [...new Set(items)]; return list.length?`<details class="api-warning tm-notes"${open?' open':''}><summary><svg class="tm-i" aria-hidden="true"><use href="#i-alert"></use></svg><strong>Lưu ý</strong><span class="tm-count">${list.length}</span></summary><ul>${list.map(w=>`<li>${esc(w)}</li>`).join('')}</ul></details>`:''; };
  const budgetLegacy = b => `<div class="api-card"><h3>Chi phí đã có dữ liệu: ${money(b.known_subtotal)}</h3><p>${b.status==='incomplete'?'Chưa đủ dữ liệu để kết luận tổng chi phí.':b.status==='over_budget'?'Chi phí đã biết vượt ngân sách.':'Các khoản đã tính nằm trong ngân sách.'}</p>${b.estimated_low_vnd!=null?`<p><strong>Ước tính theo khoảng giá nguồn: ${money(b.estimated_low_vnd)} – ${money(b.estimated_high_vnd)}</strong> (chưa gồm các khoản bên dưới)</p><details${(b.estimate_basis||[]).some(x=>x.includes('do bạn nhập'))?' open':''}><summary>Cách tính</summary><ul>${b.estimate_basis.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:(b.estimate_basis||[]).length?`<details${b.estimate_basis.some(x=>x.includes('do bạn nhập'))?' open':''}><summary>Đã tính gồm</summary><ul>${b.estimate_basis.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:''}${b.unknown_items.length?`<p>Chưa tính được: ${b.unknown_items.map(esc).join(', ')}. Không coi các khoản này là 0.</p>`:''}</div>`;
  // Whole-trip estimate from the budget agent: a stacked bar per category against the budget.
  const styles = {budget: 'Tiết kiệm', mid: 'Vừa phải', high: 'Cao cấp'};
  const colors = {tickets: '#F26B4F', places: '#8FB36A', lodging: '#0E7C7B', food: '#E9A23B', transport: '#3C7CA8', other: '#8C6BB1'};
  const costKinds = {sourced: 'có nguồn', reference: 'giá tham khảo', user: 'do bạn nhập'};
  const span = (lo, hi) => Number(lo) === Number(hi) ? money(lo) : `${money(lo)} – ${money(hi)}`;
  // Khối chi phí: thanh màu theo từng loại so với ngân sách, bảng chi tiết, gợi ý tiết kiệm, khoản chưa
  // biết giá.
  const budget = b => {
    if (!b.lines || !b.lines.length || b.verdict === 'unknown' || b.total_high_vnd == null) return budgetLegacy(b);
    const cap = Number(b.budget_vnd), top = Math.max(cap, Number(b.total_high_vnd)) || 1;
    const verdict = {fits: ['#e3f3e6', '#1f6b35', `Đủ ngân sách: còn dư ít nhất ${money(cap - b.total_high_vnd)}`],
      tight: ['#fff5dc', '#8a5a00', `Sát ngân sách: chi mức cao có thể thiếu tới ${money(b.total_high_vnd - cap)}`],
      over: ['#fde8e8', '#a32424', `Vượt ngân sách: thiếu ít nhất ${money(b.total_low_vnd - cap)}`]}[b.verdict];
    const bar = b.lines.map(l => `<span title="${esc(l.label)}: ${esc(span(l.low_vnd, l.high_vnd))}" style="width:${(Number(l.high_vnd) / top * 100).toFixed(2)}%;background:${colors[l.category] || '#999'}"></span>`).join('');
    const rows = b.lines.map(l => `<tr><td><i style="background:${colors[l.category] || '#999'}"></i>${esc(l.label)}</td><td>${esc(span(l.low_vnd, l.high_vnd))}</td><td class="api-meta">${esc(l.detail)} · ${costKinds[l.kind]}${(l.sources || []).length ? ` · ${l.sources.map((u, k) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">nguồn ${k + 1}</a>`).join(' ')}` : ''}</td></tr>`).join('');
    const tips = (b.savings || []).length ? `<h4>Gợi ý tiết kiệm</h4><ul>${b.savings.map(t => `<li><strong>${esc(t.label)}</strong>: bớt tới ${money(t.saving_vnd)}. ${esc(t.detail)}</li>`).join('')}</ul><p class="api-meta">Chưa áp dụng gợi ý nào. Đổi mức chi tiêu hoặc bỏ điểm trong mục “Sửa lịch trình”.</p>` : '';
    const left = (b.unknown_items || []).filter(x => !x.startsWith('Chi phí tại'));
    return `<div class="api-card tm-budget" id="tm-budget"><h3>Chi phí ước tính: ${esc(span(b.total_low_vnd, b.total_high_vnd))}</h3>
      <p class="tm-verdict" style="background:${verdict[0]};color:${verdict[1]}">${esc(verdict[2])}</p>
      <p class="api-meta">Ngân sách ${money(cap)} · mức ${esc(styles[b.travel_style] || '')} · tối đa khoảng ${money(b.per_person_high_vnd)}/người</p>
      <div class="tm-bar" role="img" aria-label="Chi phí theo khoản so với ngân sách">${bar}<b style="left:${(cap / top * 100).toFixed(2)}%" title="Ngân sách"></b></div>
      <table class="tm-budget-table"><tbody>${rows}</tbody></table>${tips}
      ${left.length ? `<p>Chưa tính được: ${left.map(esc).join(', ')}. Không coi các khoản này là 0.</p>` : ''}
      <p class="api-meta">Lưu trú, ăn uống, đi lại là giá tham khảo từ các nguồn ghi bên trên${b.reference_checked ? ` (kiểm tra ${esc(b.reference_checked)})` : ''}, không phải báo giá. Hỏi Trợ lý AI “nếu ở khách sạn 500k/đêm thì sao” để tính thử.</p></div>`;
  };
  const empty = () => render(emptyState('<svg class="tm-i" aria-hidden="true"><use href="#i-map"></use></svg>', 'Chưa có lịch trình để hiển thị.', 'Tạo một chuyến đi mới, hoặc mở lại chuyến đã lưu trong tài khoản.', link('create', 'Tạo chuyến đi', 'button dark') + link('saved', 'Chuyến đi của tôi')));

  // --- Màn hình Tạo chuyến đi: điền sẵn ngày, kiểm tra, lưu yêu cầu rồi sang màn hình chờ ---
  if(route==='create'){
    const form=document.querySelector('[data-form=create]'), el=form.elements, status=form.querySelector('.form-status');
    const previous=read('tm-request',null);
    const iso=d=>{const x=new Date(d);x.setMinutes(x.getMinutes()-x.getTimezoneOffset());return x.toISOString().slice(0,10)};
    const plus=n=>{const x=new Date();x.setDate(x.getDate()+n);return iso(x)};
    const today=plus(0);
    el.start.min=el.end.min=today;el.start.value=plus(1);el.end.value=plus(2);
    if(previous){for(const [name,key] of Object.entries({destination:'destination',start:'start_date',end:'end_date',people:'travelers',budget:'budget_vnd',notes:'notes'}))el[name].value=previous[key]??''}
    if(previous?.travel_style)el.travel_style.value=previous.travel_style;
    if(previous&&Array.isArray(previous.interests))form.querySelectorAll('[name=interests]').forEach(box=>box.checked=previous.interests.includes(box.value));
    // A past date left over from an earlier visit would be rejected: move it forward.
    if(el.start.value<today){el.start.value=plus(1);el.end.value=plus(2)}
    const wanted=(params.get('destination')||'').trim().slice(0,200);
    if(wanted)el.destination.value=wanted;
    // Từ thanh tìm kiếm trang chủ: ?start=&end=&people= (không bắt buộc). Chỉ điền khi hợp lệ: ngày thật dạng YYYY-MM-DD,
    // không trước hôm nay, ngày về không trước ngày đi và cách tối đa 13 ngày (như kiểm tra khi gửi), số người nguyên 1–50.
    // Giá trị sai bị bỏ qua, form giữ giá trị sẵn có.
    const day=v=>{v=(params.get(v)||'').trim();if(!/^\d{4}-\d{2}-\d{2}$/.test(v))return '';const t=new Date(v+'T00:00:00Z');return !isNaN(t)&&t.toISOString().slice(0,10)===v&&v>=today?v:''};
    const span=(a,b)=>(new Date(b)-new Date(a))/86400000;
    const qStart=day('start'),qEnd=day('end');
    if(qStart&&qEnd){if(span(qStart,qEnd)>=0&&span(qStart,qEnd)<=13){el.start.value=qStart;el.end.value=qEnd}}
    else if(qStart){el.start.value=qStart;if(!(el.end.value>=qStart&&span(qStart,el.end.value)<=13)){const n=new Date(qStart+'T00:00:00Z');n.setUTCDate(n.getUTCDate()+1);el.end.value=n.toISOString().slice(0,10)}}
    else if(qEnd&&span(el.start.value,qEnd)>=0&&span(el.start.value,qEnd)<=13)el.end.value=qEnd;
    if(el.start.value)el.end.min=el.start.value;
    const qPeople=(params.get('people')||'').trim();
    if(/^\d{1,2}$/.test(qPeople)&&+qPeople>=1&&+qPeople<=50)el.people.value=String(+qPeople);
    const hint=form.querySelector('#tm-budget-hint');
    const showBudget=()=>{const v=Number(el.budget.value),n=Number(el.people.value);if(hint)hint.textContent=v>0?`${money(v)}${n>1?` · khoảng ${money(Math.round(v/n))}/người`:''}`:''};
    el.budget.addEventListener('input',showBudget);el.people.addEventListener('input',showBudget);showBudget();
    el.start.addEventListener('change',()=>{if(el.start.value){el.end.min=el.start.value;if(el.end.value<el.start.value)el.end.value=el.start.value}});
    needsLogin().then(need=>{if(need){const note=document.createElement('p');note.className='tm-note';note.innerHTML=`Bạn cần ${link('login&next=%3Fview%3Dcreate','đăng nhập','')} để lập lịch trình. Cứ điền trước, thông tin sẽ được giữ lại.`;status.before(note)}});
    form.addEventListener('submit',async e=>{
      e.preventDefault();e.stopImmediatePropagation();
      const f=new FormData(form);
      const days=(new Date(f.get('end'))-new Date(f.get('start')))/86400000;
      if(days<0){status.textContent='Ngày kết thúc phải bằng hoặc sau ngày khởi hành.';return}
      if(days>13){status.textContent='Chuyến đi dài tối đa 14 ngày.';return}
      const request={destination:f.get('destination').trim(),start_date:f.get('start'),end_date:f.get('end'),travelers:Number(f.get('people')),budget_vnd:f.get('budget'),interests:f.getAll('interests'),notes:f.get('notes').trim(),travel_style:f.get('travel_style')||'mid'};
      try{save('tm-request',request)}catch{status.textContent='Trình duyệt đang chặn lưu dữ liệu tạm. Hãy tắt chế độ chặn rồi thử lại.';return}
      location.href=await needsLogin()?'?view=login&next='+encodeURIComponent('?view=loading'):'?view=loading';
    },true);
  }
  // --- Màn hình chờ: bắt đầu job tạo lịch, hỏi tiến độ mỗi 2 giây, hiện từng bước. Tải lại trang vẫn theo
  // dõi tiếp nhờ mã job lưu trong tab (tm-job) ---
  if(route==='loading'){
    const request=read('tm-request',null);
    if(!request){empty();return}
    const signedIn=!!session()?.user;
    const main=render(`<div class="tm-loading"><div class="tm-spinner" aria-hidden="true"></div><span class="tm-pill">${esc(request.destination)} · ${request.travelers} người</span><h1>Đang chuẩn bị<br>chuyến đi của bạn.</h1><ol class="tm-steps" id="tm-steps"><li>Tìm địa danh, quán ăn, nơi ở và thời tiết</li><li>Chọn và xếp hạng địa điểm</li><li>Gemini xếp lịch từng ngày rồi tự kiểm tra</li><li>Tính chi phí và lưu chuyến đi</li></ol><p role="status" id="planning-status" class="api-meta">Đang bắt đầu…</p><p class="api-meta" id="planning-note">${signedIn?'Bạn có thể đóng trang này: lịch trình vẫn được tạo và tự lưu vào Chuyến đi của tôi.':'Thường mất khoảng 10–30 giây; điểm đến lần đầu được tìm có thể lâu hơn.'}</p><button class="button outline" id="cancel-plan">Thôi chờ</button></div>`);
    // The plan runs as a job on the server; this page only asks which stage it reached.
    // The job id is kept for this tab, so a reload resumes the same job instead of starting another.
    // Ánh xạ bước của máy chủ sang 4 bước hiển thị trên trang.
    const STEP={queued:0,places:0,searching:0,ranking:1,scheduling:2,revising:2,budget:3,saving:3};
    const statusLine=main.querySelector('#planning-status'), steps=[...main.querySelectorAll('#tm-steps li')];
    const key=JSON.stringify(request), started=Date.now();
    let stopped=false, timer=null, misses=0;
    steps[0].className='active';
    const show=job=>{const k=STEP[job.stage]??0;steps.forEach((li,i)=>{li.className=i<k?'done':i===k?'active':''});statusLine.textContent=`${job.stage_label} · ${Math.round(job.elapsed_s)} giây`};
    const forget=()=>{try{sessionStorage.removeItem('tm-job')}catch{}};
    main.querySelector('#cancel-plan').onclick=()=>{stopped=true;clearTimeout(timer);forget();location.href=signedIn?'?view=saved':'?view=create'};
    const fail=error=>{
      if(stopped)return;
      forget();
      if(error.auth){render(loginGate('Đăng nhập để TravelMate lập lịch trình. Thông tin bạn vừa nhập vẫn được giữ.','?view=loading'));return}
      render(emptyState('<svg class="tm-i" aria-hidden="true"><use href="#i-alert"></use></svg>','Chưa tạo được lịch trình.',`<span class="api-error" role="alert">${esc(error.message)}</span>`,link('loading','Thử lại','button dark')+link('create','Sửa thông tin')));
    };
    const done=job=>{
      forget();
      const result=job.result, record={request,result};
      if(job.trip_id)record.trip_id=job.trip_id;  // the server already saved it to the user's trips
      const finish=()=>{save('tm-plans',[record,...records()].slice(0,20));save('tm-current',result.request_id);location.replace('?view=plan&id='+encodeURIComponent(result.request_id))};
      if(signedIn&&!job.trip_id)api('/api/v1/me/trips',{request,result}).then(t=>{record.trip_id=t.id}).catch(()=>{}).finally(finish);else finish();
    };
    // Hỏi trạng thái job; xong thì lưu kết quả và chuyển sang trang lịch trình, lỗi thì hiện thông báo kèm
    // nút Thử lại.
    const poll=async id=>{
      if(stopped)return;
      let job;
      try{job=await api('/api/v1/plans/jobs/'+encodeURIComponent(id),null,undefined,'GET');misses=0}
      catch(error){
        // A dropped connection is retried; the server answering "no such job" or "sign in" is final.
        if(error.auth||error.status===404||++misses>5){fail(error);return}
        timer=setTimeout(()=>poll(id),3000);return;
      }
      if(stopped)return;
      show(job);
      if(job.status==='done'){done(job);return}
      if(job.status==='failed'){fail(Error(job.error||'Chưa tạo được lịch trình. Vui lòng thử lại.'));return}
      if(Date.now()-started>15*60*1000){fail(Error('Đã chờ quá lâu. Bạn có thể thử lại.'));return}
      timer=setTimeout(()=>poll(id),2000);
    };
    (async()=>{
      const pending=read('tm-job',null);
      if(pending?.key===key){poll(pending.id);return}
      try{
        const job=await api('/api/v1/plans/jobs',request);
        save('tm-job',{id:job.job_id,key});show(job);
        timer=setTimeout(()=>poll(job.job_id),1500);
      }catch(error){
        if(error.jobId){  // a plan this account started earlier is still running: wait for it
          main.querySelector('#planning-note').textContent='Bạn đang có một lịch trình khác đang được tạo; đang chờ nó xong.';
          save('tm-job',{id:error.jobId,key});poll(error.jobId);return;
        }
        fail(error);
      }
    })();
  }
  // --- Trang lịch trình (và trang một ngày): ảnh bìa, thẻ từng ngày có ảnh nhỏ, chi phí, cảnh báo, nơi ở
  // ---
  if(route==='plan'||route==='day'){
    const record=current();if(!record){empty();return}
    const {request,result}=record;
    const places=new Map(result.places.map(p=>[p.id,p]));
    const dayIndex=Number(params.get('day')||0);
    const day=result.draft.days[dayIndex];
    const fmt=d=>new Date(d+'T00:00:00').toLocaleDateString('vi-VN',{weekday:'short',day:'2-digit',month:'2-digit'});
    // Covers show the places themselves: a real photo first, an illustration only if there is none.
    // Ảnh bìa và ảnh đầu thẻ ngày chỉ dùng ảnh thật của địa điểm, không dùng ảnh minh hoạ.
    const real=p=>p?.photo&&!p.photo.illustration;
    const firstPhoto=d=>{const ps=d.activities.map(a=>places.get(a.place_id));return ps.find(real)||ps.find(p=>p?.photo)};
    const cover=(route==='day'&&day&&firstPhoto(day))||result.draft.days.map(d=>d.activities.map(a=>places.get(a.place_id)).find(real)).find(Boolean)||result.places.find(real)||result.draft.days.map(firstPhoto).find(Boolean);
    const thumb=p=>p?.photo&&safeUrl(p.photo.url)?`<img class="tm-thumb" src="${esc(safeUrl(p.photo.url))}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">`:'<span class="tm-thumb tm-thumb-empty" aria-hidden="true"></span>';
    const heading=`<section class="tm-plan-hero">${photo(cover,'tm-plan-cover')}<div class="tm-plan-hero-text"><span class="tm-pill">${result.mode==='demo'?'DEMO · DỮ LIỆU GIẢ LẬP':'BẢN PHÁC THẢO · CHƯA XÁC MINH'}</span><h1>${esc(request.destination)}</h1><div class="tm-chips"><span><svg class="tm-i" aria-hidden="true"><use href="#i-calendar"></use></svg> ${esc(fmt(request.start_date))} → ${esc(fmt(request.end_date))}</span><span><svg class="tm-i" aria-hidden="true"><use href="#i-users"></use></svg> ${request.travelers} người</span><span><svg class="tm-i" aria-hidden="true"><use href="#i-wallet"></use></svg> Ngân sách ${money(request.budget_vnd)}</span>${request.travel_style?`<span>Mức ${esc((styles[request.travel_style]||'').toLowerCase())}</span>`:''}<span><svg class="tm-i" aria-hidden="true"><use href="#i-calendar"></use></svg> ${result.draft.days.length} ngày · ${result.draft.days.reduce((n,d)=>n+d.activities.length,0)} điểm</span></div></div></section>`;
    const requestId=`<p class="api-meta tm-request-id">Mã yêu cầu: ${esc(result.request_id)}</p>`;
    if(route==='plan'){
      render(heading+`<div class="tm-plan-layout"><div class="tm-plan-main"><div id="tm-plan-account"></div><h2 class="tm-section-title">Lịch trình từng ngày</h2><div class="tm-days">${result.draft.days.map((d,i)=>{return `<article class="tm-day-card">${photo(d.activities.map(a=>places.get(a.place_id)).find(real),'tm-day-photo')}<div class="tm-day-body"><div class="tm-day-top"><span class="tm-day-label"><b>Ngày ${i+1}</b>${esc(fmt(d.date))}</span>${dayWeather(result.weather,d.date)}</div><ol class="tm-mini-timeline">${d.activities.map((a,k)=>`<li><time>${time(a.start_minute)}</time>${thumb(places.get(a.place_id))}<span>${esc(places.get(a.place_id)?.name||a.place_id)}</span></li>${freeNote(result,d,k)}`).join('')}</ol>${link(`day&id=${encodeURIComponent(result.request_id)}&day=${i}`,'Xem chi tiết ngày →','button outline tm-day-link')}</div></article>`}).join('')}</div>${stays(result.stays, request, result)}<div class="api-actions tm-plan-actions"><button type="button" class="button outline" id="tm-print"><svg class="tm-i" aria-hidden="true"><use href="#i-printer"></use></svg> In / lưu PDF</button>${link('create','Tạo chuyến đi mới')}${link('saved','Chuyến đi của tôi')}</div>${requestId}</div><aside class="tm-plan-side">${budget(result.budget)}${warnings([...result.warnings,...result.weather.warnings], true)}${selfCheck(result.self_check)}${planningTrace(result.planning)}</aside></div>`).querySelector('#tm-print').onclick=()=>window.print();
    } else if(day){
      const weather=result.weather.days.find(w=>w.date===day.date);
      render(heading+`<div class="api-actions">${link(`plan&id=${encodeURIComponent(result.request_id)}`,'← Tổng quan')}${result.draft.days.map((d,i)=>`<a class="button ${i===dayIndex?'dark':'outline'}" href="?view=day&id=${encodeURIComponent(result.request_id)}&day=${i}"${i===dayIndex?' aria-current="page"':''}>Ngày ${i+1}</a>`).join('')}</div><div class="tm-day-head"><h2>Ngày ${dayIndex+1} · ${esc(fmt(day.date))}</h2>${dayWeather(result.weather,day.date)}</div><section class="tm-day-map-wrap" aria-label="Bản đồ đường đi ngày ${dayIndex+1}"><div id="tm-day-map" class="tm-day-map"></div><p id="tm-route-summary" class="api-meta" role="status">Đang tải bản đồ…</p></section>`+'<ol class="tm-timeline">'+day.activities.map((a,k)=>{
        const p=places.get(a.place_id);
        return `<li class="tm-stop"><div class="tm-stop-time"><strong>${time(a.start_minute)}</strong><span>${time(a.end_minute)}</span></div><article class="api-card tm-stop-card">${photo(p,'tm-stop-photo')}<div class="tm-stop-body"><h3>${p?`<a href="?view=place&id=${encodeURIComponent(p.id)}">${esc(p.name)}</a>`:esc(a.place_id)}</h3>${kind(p)?`<p class="api-meta">${esc(kind(p))}</p>`:''}${stars(p)}<p>${esc(p?.address||'Chưa có địa chỉ')}</p><p>${esc(price(p))}</p>${ticketSource(p)}${hours(p, plannedBadge(p, day.date, a.start_minute))}<p>${placeLinks(p)}</p><p class="api-meta">Nguồn: ${esc(p?.attribution||p?.source||'Chưa xác định')}</p></div></article></li>${freeNote(result,day,k)}`;
      }).join('')+'</ol>'+warnings(result.warnings));
      dayMap(day.activities.map(a=>places.get(a.place_id)));
    }else empty();
  }
  // --- Chuyến đi đã tạo khi chưa đăng nhập (chỉ trong tab này) ---
  if(route==='saved'&&!session()?.user){
    const list=records();
    render(head('CHUYẾN ĐI CỦA TÔI','Chuyến đi của bạn.','Đây là các lịch trình tạo trong lần truy cập này. Đăng nhập để lưu lâu dài, chỉnh sửa và mở lại trên thiết bị khác.',link('create','Tạo chuyến đi','button dark')+link('login&next=%3Fview%3Dsaved','Đăng nhập'))
      +(list.length?`<div class="tm-trip-grid">${list.map(({request,result})=>`<article class="tm-trip-card"><div class="eyebrow">${esc(dateRange(request.start_date,request.end_date))}</div><h3>${esc(request.destination)}</h3><p>${result.draft.days.length} ngày · ${request.travelers} người · ngân sách ${money(request.budget_vnd)}</p><div class="tm-row">${link(`plan&id=${encodeURIComponent(result.request_id)}`,'Mở lịch trình','button dark')}</div></article>`).join('')}</div>`
        :emptyState('<svg class="tm-i" aria-hidden="true"><use href="#i-luggage"></use></svg>','Chưa có chuyến đi nào.','Nhập điểm đến, ngày đi và ngân sách để có bản lịch trình đầu tiên.',link('create','Tạo chuyến đi','button dark')+link('chat','Hỏi Trợ lý AI'))));
  }
  // --- Trang Khám phá: tìm địa điểm theo điểm đến, loại và từ khoá ---
  if(route==='explore'){
    const last=read('tm-explore',null);
    const q={destination:(params.get('destination')||last?.query.destination||'').slice(0,200),category:params.get('category')||last?.query.category||'attraction',keyword:(params.get('keyword')||(params.has('destination')?'':last?.query.keyword)||'').slice(0,120)};
    const cats={attraction:'Tham quan',restaurant:'Ăn uống',hotel:'Lưu trú'};
    const main=render(head('KHÁM PHÁ','Tìm nơi bạn muốn đến.','Điểm tham quan, quán ăn và nơi ở quanh một thành phố, kèm vị trí và giá tham khảo khi có.')
      +`<form id="api-search" class="tm-search"><label class="field">Thành phố / khu vực<input name="destination" required minlength="2" maxlength="200" value="${esc(q.destination)}" placeholder="Ví dụ: Đà Nẵng" autocomplete="off"></label><label class="field">Loại địa điểm<select name="category">${Object.entries(cats).map(([k,t])=>`<option value="${k}"${k===q.category?' selected':''}>${t}</option>`).join('')}</select></label><label class="field">Từ khóa (không bắt buộc)<input name="keyword" maxlength="120" value="${esc(q.keyword)}" placeholder="chay, cà phê, bảo tàng…"></label><button class="button dark">Tìm địa điểm</button></form>
      <div class="tm-quick-chips"><span>Thử nhanh:</span>${['Hà Nội','Huế','Đà Nẵng','Hội An','Đà Lạt','Nha Trang','Phú Quốc'].map(c=>`<button type="button" data-dest="${c}">${c}</button>`).join('')}</div>
      <div id="search-status" role="status" class="api-meta"></div><div id="search-warnings"></div><div id="api-results" class="api-grid"></div>`);
    const form=main.querySelector('form'),button=form.querySelector('button'),status=main.querySelector('#search-status'),results=main.querySelector('#api-results'),notes=main.querySelector('#search-warnings');
    const card=p=>`<article class="api-card">${photo(p)}<h3><a href="?view=place&id=${encodeURIComponent(p.id)}">${esc(p.name)}</a></h3>${stars(p)}${kind(p)?`<p class="api-meta">${esc(kind(p))}</p>`:''}${openBadge(p)}${p.nearby?'<p><span class="tm-nearby">Lân cận</span></p>':''}${p.rank_note?`<p class="api-meta tm-why">${esc(p.rank_note)}</p>`:''}<p>${esc(p.address||'')}</p><p>${esc(price(p))}</p><p>${mapLink(p)}</p><p class="api-meta">Nguồn: ${esc(p.attribution||p.source)}</p></article>`;
    const draw=(query,data)=>{
      status.textContent=data.places.length?`Tìm thấy ${data.places.length} địa điểm ở ${query.destination}.`:'Tìm thấy 0 địa điểm.';
      notes.innerHTML=warnings(data.warnings||[]);
      results.innerHTML=data.places.map(card).join('');
      // Không có kết quả cho từ khoá: gợi ý gần nhất thay thế, mỗi thẻ ghi lý do và khoảng cách.
      const alts=data.alternatives||[];
      if(alts.length)notes.innerHTML+=`<h2 class="tm-alt-title">Gợi ý thay thế</h2><div class="api-grid">${alts.map(card).join('')}</div>`;
      else if(!data.places.length)notes.innerHTML+=emptyState('<svg class="tm-i" aria-hidden="true"><use href="#i-search"></use></svg>','Chưa thấy địa điểm phù hợp.','Thử bỏ từ khóa, đổi loại địa điểm hoặc viết tên thành phố đầy đủ.');
      else notes.innerHTML+=`<p class="tm-next">Thấy ưng ý? ${link('create&destination='+encodeURIComponent(query.destination),`Lên lịch đi ${esc(query.destination)} →`,'')}</p>`;
    };
    const search=async()=>{
      const f=new FormData(form),query={destination:String(f.get('destination')).trim(),category:f.get('category'),keyword:String(f.get('keyword')).trim()};
      if(query.destination.length<2){form.elements.destination.focus();return}
      button.disabled=true;status.textContent='Đang tìm địa điểm…';results.replaceChildren();notes.replaceChildren();
      try{const data=await api('/api/v1/places/search',{...query,limit:12});draw(query,data);try{save('tm-explore',{query,data,at:Date.now()})}catch{}}
      catch(error){status.textContent='';notes.innerHTML=error.auth?loginGate('Đăng nhập để tìm địa điểm.'):`<p class="api-error" role="alert">${esc(error.message)}</p>`}
      finally{button.disabled=false}
    };
    form.onsubmit=e=>{e.preventDefault();search()};
    main.querySelectorAll('[data-dest]').forEach(b=>b.onclick=()=>{form.elements.destination.value=b.dataset.dest;search()});
    // Coming back from a place page within 10 minutes shows the same results; older ones are searched again,
    // so the page never presents a stale list as current. A link with ?destination= searches at once.
    // Quay lại trong 10 phút thì giữ kết quả cũ; lâu hơn thì tìm lại, để không hiện danh sách đã cũ.
    const same=last&&last.query.destination===q.destination&&last.query.category===q.category&&last.query.keyword===q.keyword;
    if(same&&Date.now()-(last.at||0)<10*60*1000)draw(last.query,last.data);
    else if((same||params.has('destination'))&&q.destination)search();
    else status.textContent='Nhập một thành phố rồi bấm “Tìm địa điểm”.';
  }
  // --- Trợ lý AI: khung chat, gợi ý câu hỏi, lịch sử hội thoại (nếu đăng nhập) ---
  if(route==='chat'){
    // Multi-agent chat behind one assistant: the page shows plain chat bubbles, not which specialist answered.
    const state=read('tm-chat',{session_id:null,messages:[]});
    const botIcon='<svg class="tm-i" aria-hidden="true"><use href="#i-sparkle"></use></svg>';
    const ideas=[['<svg class="tm-i" aria-hidden="true"><use href="#i-pin"></use></svg>','Tìm quán chay ở Huế'],['<svg class="tm-i" aria-hidden="true"><use href="#i-book"></use></svg>','Lăng Tự Đức có gì đặc biệt, giá vé bao nhiêu?'],['<svg class="tm-i" aria-hidden="true"><use href="#i-calendar"></use></svg>','Lên lịch đi Huế 2 ngày, 2 người, 5 triệu'],['<svg class="tm-i" aria-hidden="true"><use href="#i-cloud-sun"></use></svg>','Thời tiết Huế thế nào và chi phí bao nhiêu?'],['<svg class="tm-i" aria-hidden="true"><use href="#i-wallet"></use></svg>','Nếu ở khách sạn 500k/đêm thì sao?']];
    const chip=([i,t])=>`<button type="button" class="tm-chip chat-suggest" data-q="${esc(t)}">${i} ${esc(t)}</button>`;
    const main=render(`<div class="tm-chat"><aside class="tm-chat-side"><button type="button" class="button dark tm-new-chat" id="tm-chat-reset">＋ Cuộc trò chuyện mới</button></aside><section class="tm-chat-main"><div class="tm-chat-head"><h1>Trợ lý AI</h1></div><div id="tm-chat-log" class="chat-log" aria-live="polite"></div><div class="tm-chip-row">${ideas.map(chip).join('')}</div><form id="tm-chat-form" class="chat-form tm-chat-input"><textarea name="message" rows="1" required maxlength="1000" autocomplete="off" placeholder="Hỏi gì cũng được, ví dụ: Huế 3 ngày, thích biển và ăn uống" aria-label="Tin nhắn" aria-describedby="tm-chat-keys"></textarea><button class="button dark" aria-label="Gửi">Gửi ↑</button></form><p id="tm-chat-keys" class="api-meta tm-chat-keys">Enter để gửi · Shift + Enter để xuống dòng</p></section></div>`);
    const log=main.querySelector('#tm-chat-log'),form=main.querySelector('#tm-chat-form'),input=form.querySelector('textarea'),button=form.querySelector('button');
    const placeCard=p=>`<article class="api-card chat-place">${photo(p,'api-thumb')}<h4><a href="?view=place&id=${encodeURIComponent(p.id)}">${esc(p.name)}</a></h4>${kind(p)?`<p class="api-meta">${esc(kind(p))}</p>`:''}${openBadge(p)}<p>${esc(p.address||'')}</p><p>${esc(price(p))}</p><p>${placeLinks(p)}</p></article>`;
    // Thẻ lịch trình trong chat: từng ngày, ảnh, giờ, quãng đường giữa hai điểm, tổng chi phí, PDF / lưu / chia sẻ.
    const planCard=(plan,trip)=>{const by=new Map(plan.places.map(p=>[p.id,p]));return {dest:trip.destination,lo:plan.budget?.total_low_vnd,hi:plan.budget?.total_high_vnd,days:plan.draft.days.map(d=>({date:d.date,stops:d.activities.map(a=>{const p=by.get(a.place_id)||{};return {id:a.place_id,name:p.name||a.place_id,t:a.start_minute,kind:p.types?kind(p)||'':'',photo:p.photo&&safeUrl(p.photo.url)?p.photo.url:'',lat:p.latitude,lon:p.longitude}})}))}};
    const hm=t=>`${String(Math.floor(t/60)).padStart(2,'0')}:${String(t%60).padStart(2,'0')}`;
    const leg=(a,b)=>{if(a.lat==null||b.lat==null)return '';const d=meters({latitude:a.lat,longitude:a.lon},{latitude:b.lat,longitude:b.lon});return d<50?'Ngay cạnh':d<900?`${Math.round(d/10)*10} m · đi bộ khoảng ${Math.max(1,Math.round(d/80))} phút`:`${(d/1000).toFixed(1).replace('.',',')} km · xe khoảng ${Math.max(3,Math.round(d/1000*3+2))} phút`};
    const stopRow=s=>`<li class="tm-stop">${s.photo?`<img src="${esc(s.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'tm-stop-ph'}))">`:'<span class="tm-stop-ph"></span>'}<time>${hm(s.t)}</time><span class="tm-stop-name"><a href="?view=place&id=${encodeURIComponent(s.id)}">${esc(s.name)}</a>${s.kind?`<small>${esc(s.kind)}</small>`:''}</span></li>`;
    const cardHtml=m=>{const c=m.card,b=x=>`<button type="button" class="button outline tm-small" ${x}`;return `<div class="tm-chat-plan">${c.days.map((d,i)=>`<section class="tm-chat-day"><h4>Ngày ${i+1} <span>${esc(fmtDate(d.date))}</span></h4><ol>${d.stops.map((s,k)=>(k&&leg(d.stops[k-1],s)?`<li class="tm-leg" title="Khoảng cách đường thẳng giữa hai điểm">${leg(d.stops[k-1],s)}</li>`:'')+stopRow(s)).join('')}</ol></section>`).join('')}<div class="tm-chat-plan-foot">${c.hi!=null?`<p>Tổng ước tính <strong>${esc(span(c.lo,c.hi))}</strong></p>`:''}<div class="tm-row">${m.trip_id?`${b(`data-pdf="${esc(m.trip_id)}">Xuất PDF</button>`)}${link(`trip&id=${encodeURIComponent(m.trip_id)}`,'Đã lưu ✓ Mở chuyến','button outline tm-small')}${b(`data-share="${esc(m.trip_id)}">Chia sẻ link</button>`)}`:`${link(`plan&id=${encodeURIComponent(m.plan_id)}`,'Mở lịch đầy đủ','button outline tm-small')}${link('login&next=%3Fview%3Dchat','Đăng nhập để lưu, xuất PDF, chia sẻ','button dark tm-small')}`}</div></div></div>`};
    // Lịch mới nhất hiện thành thẻ (bỏ phần lịch dạng chữ trong câu trả lời); lịch cũ hơn giữ dạng chữ.
    const lastCard=()=>state.messages.map(m=>!!m.card).lastIndexOf(true);
    const bodyText=(m,i)=>i===lastCard()?m.text.split('\n\n').filter(x=>!/^Ngày \d+ \(/.test(x)).join('\n\n'):m.text;
    const bubble=(m,i)=>m.role==='user'?`<div class="chat-msg user"><p>${esc(m.text)}</p></div>`:`<div class="tm-msg-row"><span class="tm-agent-ico" aria-hidden="true">${botIcon}</span><div class="chat-msg bot"><p>${esc(bodyText(m,i))}</p>${i===lastCard()?cardHtml(m):''}${m.citations?.length?`<p class="api-meta">Nguồn: ${m.citations.filter(c=>/^https:\/\//.test(c.url)).map(c=>`<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">[${esc(c.id)}] ${esc(c.title)}</a>`).join(' · ')}</p>`:''}${m.places?.length?`<div class="api-grid chat-places">${m.places.slice(0,6).map(placeCard).join('')}</div>`:''}${m.login?`<p>${link('login&next=%3Fview%3Dchat','Đăng nhập','button dark')} ${link('signup&next=%3Fview%3Dchat','Tạo tài khoản')}</p>`:''}${m.plan_id&&i!==lastCard()?`<p>${m.trip_id?link(`trip&id=${encodeURIComponent(m.trip_id)}`,'Mở lịch trình (đã lưu vào Chuyến đi của tôi) →'):link(`plan&id=${encodeURIComponent(m.plan_id)}`,'Mở lịch trình đầy đủ →')}</p>`:''}</div></div>`;
    const draw=()=>{log.innerHTML=state.messages.map(bubble).join('')||`<div class="tm-chat-empty"><span class="tm-chat-logo"><svg class="tm-i" aria-hidden="true"><use href="#i-sparkle"></use></svg></span><h2>Bạn muốn đi đâu?</h2><p class="api-meta">Hỏi về địa điểm, lịch trình, chi phí hay thời tiết. Có thể hỏi nhiều việc trong một câu.</p><div class="tm-idea-grid">${ideas.slice(0,4).map(chip).join('')}</div></div>`;main.querySelector('.tm-chip-row').hidden=!state.messages.length;toBottom()};
    const toBottom=()=>log.scrollTo({top:log.scrollHeight,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
    // Một lượt chạy nền: mã phiên về ngay (lượt lỗi vẫn giữ ngữ cảnh), rồi hỏi tiến độ mỗi 2 giây. Lỗi mạng
    // ("Failed to fetch") thì gửi lại một lần; khi đang hỏi tiến độ thì cho mất kết nối tối đa 3 lần liền.
    const OFFLINE='Mất kết nối tới máy chủ nên mình chưa nhận được câu trả lời. Cuộc trò chuyện vẫn được giữ; bạn gửi lại câu hỏi nhé.';
    const wait=ms=>new Promise(r=>setTimeout(r,ms));
    const chatTurn=async(text,label)=>{
      let job;
      for(let attempt=0;!job;attempt++){
        try{job=await api('/api/v1/chat/jobs',{session_id:state.session_id,message:text})}
        catch(e){
          if(e.status===409&&e.jobId)job={job_id:e.jobId,status:'running'};
          else if(e instanceof TypeError&&!attempt)await wait(2000);
          else throw e;
        }
      }
      if(job.session_id){state.session_id=job.session_id;save('tm-chat',{...state,messages:state.messages.slice(-40)})}
      for(let misses=0;job.status==='running';){
        await wait(2000);
        try{job=await api(`/api/v1/chat/jobs/${encodeURIComponent(job.job_id)}`,null,undefined,'GET');misses=0;if(label&&job.stage!=='queued')label.textContent='Đang lập lịch…'}
        catch(e){if(!(e instanceof TypeError)||++misses>3)throw e}
      }
      if(job.status==='failed')throw Error(job.error||OFFLINE);
      return job.result;
    };
    // Gửi một tin nhắn và vẽ các câu trả lời (có thể từ nhiều chuyên gia).
    const send=async text=>{
      state.messages.push({role:'user',text});draw();button.disabled=true;input.value='';grow();
      const waiting=document.createElement('div');waiting.className='tm-typing';waiting.setAttribute('role','status');waiting.innerHTML='<i></i><i></i><i></i><small><span class="sr-only">Trợ lý đang trả lời</span></small>';log.append(waiting);toBottom();
      try{
        const r=await chatTurn(text,waiting.querySelector('small'));
        state.session_id=r.session_id;
        for(const reply of (r.replies?.length?r.replies:[r.reply])){
          const m={role:'assistant',agent:reply.agent,text:reply.text,places:reply.places,citations:reply.citations};
          if(reply.plan&&reply.trip){m.card=planCard(reply.plan,reply.trip);save('tm-plans',[{request:reply.trip,result:reply.plan,trip_id:r.trip_id||undefined},...records().filter(x=>x.result?.request_id!==reply.plan.request_id)].slice(0,20));save('tm-current',reply.plan.request_id);m.plan_id=reply.plan.request_id;if(r.trip_id)m.trip_id=r.trip_id}
          state.messages.push(m);
        }
        loadHistory();
      }catch(error){state.messages.push({role:'assistant',agent:'concierge',text:error instanceof TypeError?OFFLINE:error.message,login:!!error.auth})}
      finally{save('tm-chat',{...state,messages:state.messages.slice(-40)});button.disabled=false;draw();input.focus()}
    };
    form.onsubmit=e=>{e.preventDefault();const t=input.value.trim();if(t&&!button.disabled)send(t)};
    const grow=()=>{input.style.height='auto';input.style.height=Math.min(input.scrollHeight,160)+'px'};
    input.addEventListener('input',grow);
    input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();form.requestSubmit()}});
    log.addEventListener('click',async e=>{
      const pdf=e.target.closest('[data-pdf]'),share=e.target.closest('[data-share]');
      if(pdf)window.tm.exportPdf(pdf.dataset.pdf,pdf);
      if(share){const url=new URL(`?view=trip&id=${encodeURIComponent(share.dataset.share)}`,location.href).href;
        try{if(navigator.share)await navigator.share({title:'Lịch trình TravelMate',url});else{await navigator.clipboard.writeText(url);notify('Đã chép link chuyến đi. Người nhận cần được bạn mời trong “Chuyến đi của tôi” mới mở được.')}}catch(err){if(err.name!=='AbortError')notify('Không chép được link: '+url)}}
    });
    main.addEventListener('click',e=>{const b=e.target.closest('.chat-suggest');if(b&&!button.disabled)send(b.dataset.q||b.textContent.trim())});
    main.querySelector('#tm-chat-reset').onclick=()=>{state.session_id=null;state.messages=[];save('tm-chat',state);draw();loadHistory()};
    // Signed-in users: earlier conversations are kept in their account.
    const history=document.createElement('section');history.className='tm-chat-history';history.id='tm-chat-history';main.querySelector('.tm-chat-side').append(history);
    function loadHistory(){
      if(!session()?.user){history.innerHTML=`<p class="api-meta">Đăng nhập để lưu các cuộc trò chuyện và tự lưu lịch trình vào tài khoản.</p>${link('login&next=%3Fview%3Dchat','Đăng nhập')}`;return}
      api('/api/v1/me/chats',null,undefined,'GET').then(list=>{
        history.innerHTML=`<div class="side-label">GẦN ĐÂY</div>${list.map(c=>`<div class="tm-history-row${c.id===state.session_id?' active':''}"><button type="button" class="tm-history-open" data-open-chat="${esc(c.id)}"><span>${esc(c.title)}</span><small>${(d=>`${String(d.getDate()).padStart(2,'0')}/${String(d.getMonth()+1).padStart(2,'0')} · ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`)(new Date(c.updated_at*1000))}</small></button><button type="button" class="tm-history-del" data-del-chat="${esc(c.id)}" aria-label="Xoá cuộc trò chuyện" title="Xoá">×</button></div>`).join('')||'<p>Chưa có cuộc trò chuyện nào được lưu.</p>'}`;
      }).catch(()=>{history.textContent=''});
    }
    history.onclick=async e=>{
      const open=e.target.dataset.openChat, del=e.target.dataset.delChat;
      try{
        if(open){const c=await api(`/api/v1/me/chats/${encodeURIComponent(open)}`,null,undefined,'GET');state.session_id=c.id;state.messages=c.messages.map(m=>({role:m.role,agent:m.agent,text:m.text,places:m.places,citations:m.citations}));save('tm-chat',state);draw()}
        if(del&&await dialog({title:'Xoá cuộc trò chuyện này?',text:'Nội dung cuộc trò chuyện sẽ bị xoá khỏi tài khoản.',ok:'Xoá',danger:true})){await api(`/api/v1/me/chats/${encodeURIComponent(del)}`,null,undefined,'DELETE');if(state.session_id===del){state.session_id=null;state.messages=[];save('tm-chat',state);draw()}loadHistory()}
      }catch(err){notify(err.message)}
    };
    loadHistory();
    draw();
    const asked=(params.get('q')||'').trim().slice(0,1000);
    if(asked){input.value=asked;input.focus()}
  }
})();
