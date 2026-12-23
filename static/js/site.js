// Small progressive enhancements for the DormBiz theme.
document.addEventListener('submit', function (event) {
  var form = event.target;
  if (!form || form.tagName !== 'FORM') { return; }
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
