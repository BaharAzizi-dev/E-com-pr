// Small progressive enhancements for the DormBiz theme.
(function () {
  var wholeNumberMessages = {
    price: {
      empty: 'قیمت الزامی است.',
      negative: 'قیمت باید یک عدد صحیح مثبت (بدون متن، اعشار یا علامت منفی) باشد.',
      invalid: 'قیمت باید یک عدد صحیح مثبت (بدون متن، اعشار یا علامت منفی) باشد.',
      zero: 'قیمت باید بزرگ‌تر از صفر باشد.'
    },
    stock: {
      empty: 'موجودی فیزیکی الزامی است؛ فقط عدد صحیح غیرمنفی بنویس.',
      negative: 'موجودی فیزیکی نمی‌تواند منفی باشد.',
      invalid: 'موجودی فیزیکی باید یک عدد صحیح غیرمنفی باشد؛ متن، اعشار یا علامت منفی مجاز نیست. واحد را در فیلد «واحد» بنویس.',
      zero: ''
    }
  };
  function normalizeDigits(value) {
    var out = '';
    for (var i = 0; i < value.length; i++) {
      var code = value.charCodeAt(i);
      if (code >= 0x06F0 && code <= 0x06F9) {
        out += String.fromCharCode(code - 0x06F0 + 48);
      } else if (code >= 0x0660 && code <= 0x0669) {
        out += String.fromCharCode(code - 0x0660 + 48);
      } else {
        out += value.charAt(i);
      }
    }
    return out;
  }
  function wholeNumberError(field) {
    var kind = field.getAttribute('data-whole-number');
    var messages = wholeNumberMessages[kind] || wholeNumberMessages.stock;
    var raw = normalizeDigits(String(field.value || '')).trim();
    if (!raw) { return messages.empty; }
    if (/^-\d+$/.test(raw)) { return messages.negative; }
    if (!/^\d+$/.test(raw)) { return messages.invalid; }
    if (kind === 'price' && Number(raw) <= 0) { return messages.zero; }
    return '';
  }
  function clearWholeNumberError(field) {
    field.setCustomValidity('');
    field.removeAttribute('aria-invalid');
    var container = field.parentNode;
    if (!container) { return; }
    var box = container.querySelector('[data-client-error-for="' + field.name + '"]');
    if (box) { box.remove(); }
  }
  function showWholeNumberError(field, message) {
    field.setCustomValidity(message);
    field.setAttribute('aria-invalid', 'true');
    var container = field.parentNode;
    if (!container) { return; }
    var box = container.querySelector('[data-client-error-for="' + field.name + '"]');
    if (!box) {
      box = document.createElement('small');
      box.className = 'error';
      box.setAttribute('role', 'alert');
      box.setAttribute('data-client-error-for', field.name);
      field.insertAdjacentElement('afterend', box);
    }
    box.textContent = message;
  }
  function validateWholeNumberFields(form) {
    var firstInvalid = null;
    form.querySelectorAll('[data-whole-number]').forEach(function (field) {
      var message = wholeNumberError(field);
      if (message) {
        showWholeNumberError(field, message);
        if (!firstInvalid) { firstInvalid = field; }
      } else {
        clearWholeNumberError(field);
      }
    });
    if (firstInvalid) {
      firstInvalid.focus();
      return false;
    }
    return true;
  }
  document.addEventListener('input', function (event) {
    var field = event.target;
    if (field && field.matches && field.matches('[data-whole-number]')) {
      clearWholeNumberError(field);
    }
  });
  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form || form.tagName !== 'FORM') { return; }
    if (form.querySelector('[data-whole-number]') && !validateWholeNumberFields(form)) {
      event.preventDefault();
      delete form.dataset.submitting;
      return;
    }
    if (form.dataset.submitting === '1') {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = '1';
    window.setTimeout(function () {
      if (!form.isConnected) { return; }
      form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(function (button) {
        button.disabled = true;
      });
    }, 0);
  });
})();

document.addEventListener('click', function (event) {
  var more = event.target.closest('#show-more');
  if (!more) { return; }
  event.preventDefault();
  var page = more.dataset.nextPage;
  if (!page) { return; }
  var original = more.textContent;
  more.textContent = 'در حال بارگذاری...';
  more.setAttribute('aria-busy', 'true');
  fetch('/products/more/?page=' + encodeURIComponent(page), {
    headers: { 'X-Requested-With': 'fetch' }
  }).then(function (response) {
    if (!response.ok) { throw new Error('failed'); }
    var hasMore = response.headers.get('X-Has-More') === '1';
    var nextPage = response.headers.get('X-Next-Page') || '';
    return response.text().then(function (html) {
      var grid = document.getElementById('product-grid');
      if (!grid) { return; }
      var tpl = document.createElement('template');
      tpl.innerHTML = html.trim();
      while (tpl.content.firstElementChild) {
        grid.appendChild(tpl.content.firstElementChild);
      }
      more.removeAttribute('aria-busy');
      if (hasMore && nextPage) {
        more.dataset.nextPage = nextPage;
        more.href = '?page=' + encodeURIComponent(nextPage);
        more.textContent = 'نمایش بیشتر';
      } else {
        more.remove();
      }
    });
  }).catch(function () {
    more.removeAttribute('aria-busy');
    more.textContent = original;
    window.location.href = more.href;
  });
});

(function () {
  var modal = document.getElementById('room-consent-modal');
  if (!modal) { return; }
  function closeAsAnonymous() {
    var closeForm = document.getElementById('room-consent-close-form');
    if (closeForm) { closeForm.submit(); }
  }
  modal.querySelectorAll('[data-modal-close]').forEach(function (button) {
    button.addEventListener('click', closeAsAnonymous);
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closeAsAnonymous(); }
  });
  var first = modal.querySelector('input[name="public_room_label"]');
  if (first) { first.focus(); }
})();

(function () {
  document.querySelectorAll('[data-slideshow]').forEach(function (gallery) {
    var slides = Array.prototype.slice.call(gallery.querySelectorAll('.slide'));
    var thumbs = Array.prototype.slice.call(gallery.querySelectorAll('.slide-thumb'));
    if (slides.length <= 1) { return; }
    var current = 0;
    function show(index) {
      current = (index + slides.length) % slides.length;
      slides.forEach(function (slide, i) {
        slide.classList.toggle('is-active', i === current);
      });
      thumbs.forEach(function (thumb, i) {
        var active = i === current;
        thumb.classList.toggle('is-active', active);
        thumb.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    }
    thumbs.forEach(function (thumb) {
      thumb.addEventListener('click', function () {
        show(parseInt(thumb.dataset.slideThumb, 10));
      });
    });
    var prev = gallery.querySelector('.slide-prev');
    var next = gallery.querySelector('.slide-next');
    if (prev) { prev.addEventListener('click', function () { show(current - 1); }); }
    if (next) { next.addEventListener('click', function () { show(current + 1); }); }
    gallery.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowLeft') { event.preventDefault(); show(current + 1); }
      if (event.key === 'ArrowRight') { event.preventDefault(); show(current - 1); }
    });
    var main = gallery.querySelector('.slides-main');
    if (main) {
      var startX = null;
      main.addEventListener('touchstart', function (event) {
        if (event.touches.length === 1) { startX = event.touches[0].clientX; }
      }, { passive: true });
      main.addEventListener('touchend', function (event) {
        if (startX === null) { return; }
        var endX = event.changedTouches[0].clientX;
        var delta = endX - startX;
        startX = null;
        if (Math.abs(delta) < 40) { return; }
        show(delta < 0 ? current + 1 : current - 1);
      }, { passive: true });
    }
  });
})();

(function () {
  var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-countdown]'));
  if (!nodes.length) { return; }
  function padNumber(value) { return String(value); }
  function tick() {
    var now = Date.now();
    nodes.forEach(function (node) {
      var deadline = new Date(node.dataset.deadline).getTime();
      if (isNaN(deadline)) { return; }
      var left = Math.max(0, Math.floor((deadline - now) / 1000));
      if (left === 0) {
        node.textContent = '(مهلت تمام شده)';
        return;
      }
      var days = Math.floor(left / 86400);
      var hours = Math.floor((left % 86400) / 3600);
      var minutes = Math.floor((left % 3600) / 60);
      var seconds = left % 60;
      var parts = [];
      if (days > 0) { parts.push(padNumber(days) + ' روز'); }
      if (hours > 0) { parts.push(padNumber(hours) + ' ساعت'); }
      parts.push(padNumber(minutes) + ' دقیقه');
      parts.push(padNumber(seconds) + ' ثانیه');
      node.textContent = '(' + parts.join(' و ') + ' باقی‌مانده)';
    });
  }
  tick();
  window.setInterval(tick, 1000);
})();
