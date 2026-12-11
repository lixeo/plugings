// Executed only on the pinned tab. The options contain constants and a random
// per-call marker. The question and response never become JavaScript source.
({ startUrl, phase, marker, expectedPath }) => {
  const url = new URL(location.href);
  const start = new URL(startUrl);
  if (url.href === 'about:blank') return { kind: 'loading' };
  if (/^(accounts|consent)\.google\.com$/.test(url.hostname) ||
      (url.hostname.endsWith('.google.com') && url.pathname.startsWith('/sorry/'))) {
    return { kind: 'gate' };
  }
  const gemini = start.origin === 'https://gemini.google.com';
  const home = gemini ? /^\/(?:u\/\d+\/)?app\/?$/.test(url.pathname) : url.href === start.href;
  const thread = gemini && /^\/(?:u\/\d+\/)?app\/[\w-]+\/?$/.test(url.pathname);
  if (url.origin !== start.origin || (!home && !thread)) return { kind: 'other' };
  const root = document.documentElement;
  if (phase === 'answer') {
    if (expectedPath && url.pathname !== expectedPath) return { kind: 'other' };
    if (!expectedPath && marker && root?.getAttribute('data-gw-armed') !== marker) return { kind: 'other' };
  }

  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const visible = e => e.getClientRects().length > 0 &&
    getComputedStyle(e).visibility === 'visible' && !e.closest('[hidden],[inert],[aria-hidden=true]');
  const outsideTurn = e => !e.closest('user-query,model-response,message-content');
  const label = e => (e.getAttribute('aria-label') || e.innerText || '').trim();
  const dialogs = all('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true],mat-dialog-container,mat-bottom-sheet-container')
    .filter(e => visible(e) && outsideTurn(e));
  const challenge = all('iframe[src*="/recaptcha/api2/bframe"],iframe[src*="/recaptcha/enterprise/bframe"],#captcha-form')
    .some(e => visible(e) && outsideTurn(e));
  if (dialogs.length || challenge) return { kind: 'gate' };
  if (document.readyState === 'loading') return { kind: 'loading' };

  const input = all('rich-textarea [contenteditable=true][role=textbox],input-area-v2 textarea,textarea[aria-label]')
    .filter(e => visible(e) && outsideTurn(e) && !e.disabled && !e.readOnly);
  const editor = input.length === 1 ? input[0] : null;
  const area = editor?.closest('input-area-v2,input-area,chat-input,form') || editor?.parentElement;
  const buttons = area ? all('button,[role=button]', area).filter(visible) : [];
  const enabled = e => !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const icon = e => e.querySelector('mat-icon, [data-mat-icon-name]')?.getAttribute('data-mat-icon-name') || '';
  const streamingButton = e => /^(stop|cancel response|停止|暫停|终止|中止)/i.test(label(e)) ||
    e.matches('.stop-button,[data-test-id="stop-button"]') || /^(stop|stop_circle)$/.test(icon(e));
  const sendingButton = e => !streamingButton(e) && enabled(e) && (
    e.matches('.send-button, [data-test-id="send-button"], [data-testid="send-button"]') ||
    /^(send(?: message| prompt)?|submit(?: prompt)?|发送(?:消息|提示|问题)?|傳送(?:訊息|提示)?|提交)$/i.test(label(e)) ||
    icon(e) === 'send');
  const stop = buttons.some(streamingButton);
  const sends = buttons.filter(sendingButton);
  const file = area && (all('input[type=file]', area).some(e => e.files?.length > 0) ||
    all('file-chip,attachment-chip,uploaded-file,upload-preview,file-preview,.file-preview,.attachment-chip,[data-test-id="file-preview"]', area).some(visible) ||
    (editor && editor.querySelector('img,[contenteditable=false]')));

  // Chromium's innerText can synthesize extra blank lines between editor
  // paragraphs. Read each real line, including an explicitly empty one.
  function textOf(el) {
    if (el instanceof HTMLTextAreaElement) return el.value;
    const nodes = Array.from(el.childNodes);
    if (nodes.length && nodes.every(n => n.nodeType === 1 && /^(P|DIV)$/.test(n.tagName))) {
      return nodes.map(n => n.childNodes.length === 1 && n.firstChild.nodeName === 'BR' ? '' : n.innerText).join('\n');
    }
    if (!el.textContent && el.querySelector(':scope > br:only-child')) return '';
    return el.innerText;
  }
  const draft = editor ? textOf(editor) : '';
  const users = all('user-query').filter(visible);
  const models = all('model-response').filter(visible);
  const alertSelector = '[role=alert],[role=status],[aria-live=assertive],mat-snack-bar-container,.mdc-snackbar__label,.error-message,.error-container,[data-test-id="error-message"]';
  const errorText = /try again|went wrong|unable to|limit reached|temporarily unavailable|稍后再试|出了点问题|出现了?错误|出错了|发生错误|网络错误|暂时无法|达到.*上限|無法完成|發生錯誤/i;
  const siteError = () => all(alertSelector).some(e => visible(e) &&
    !e.closest('user-query,message-content,.markdown,rich-textarea') && errorText.test(e.innerText));
  if (siteError() || (marker && !models.length && root.getAttribute('data-gw-site-error') === marker)) {
    return { kind: 'site_error' };
  }
  const login = !editor && all('a,button').some(e => visible(e) && outsideTurn(e) &&
    /^(sign in|log in|登录|登入|同意并继续|agree and continue)$/i.test(label(e)));
  const state = { kind: 'app', url: url.href, threadPath: thread ? url.pathname : null, home, editor: Boolean(editor), login, stop,
    users: users.length, models: models.length, files: Boolean(file), hasDraft: draft !== '' };
  if (marker && root.getAttribute('data-gw-armed') === marker) {
    state.trustedActivation = root.getAttribute('data-gw-click') === marker;
  }

  if (phase !== 'answer') {
    if (!home || !editor || users.length || models.length || file || stop) return state;
    if (phase === 'prepare' && draft === '') editor.setAttribute('data-gw-editor', marker);
    if (phase !== 'prepare' && editor.getAttribute('data-gw-editor') === marker) {
      state.draft = draft;
      if (sends.length === 1) {
        const button = sends[0];
        const rect = button.getBoundingClientRect();
        const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
        if (!hit || !button.contains(hit)) return { ...state, covered: true };
        button.setAttribute('data-gw-send', marker);
        state.send = true;
        if (phase === 'focused' && document.activeElement === button) {
          state.focused = true;
          if (root.getAttribute('data-gw-armed') !== marker) {
            root.setAttribute('data-gw-armed', marker);
            button.addEventListener('click', event => {
              if (event.isTrusted) root.setAttribute('data-gw-click', marker);
            }, { capture: true, once: true, passive: true });
            // Keep only a boolean if a short-lived UI error disappears
            // while Orca is waiting for its keyboard action to settle.
            const watch = new MutationObserver(() => {
              if (siteError()) {
                root.setAttribute('data-gw-site-error', marker);
                watch.disconnect();
              }
            });
            watch.observe(document.body, { childList: true, characterData: true, subtree: true });
            setTimeout(() => watch.disconnect(), 12000);
          }
        }
      }
    }
    return state;
  }
  if (users.length !== 1 || models.length > 1) return state;
  const user = users[0];
  const lines = all('.query-text-line', user);
  const query = user.querySelector('.query-text,[data-test-id="user-query-text"]');
  state.echo = lines.length ? lines.map(textOf).join('\n') : query ? textOf(query) : null;
  if (models.length !== 1) return state;
  const model = models[0];
  const pair = user.closest('.conversation-container');
  if (!(user.compareDocumentPosition(model) & Node.DOCUMENT_POSITION_FOLLOWING) ||
      (pair && !pair.contains(model))) return { ...state, unrelated: true };
  const contents = all('message-content', model).filter(e => visible(e) &&
    !e.closest('model-thoughts,thinking-panel,.thinking-panel,.thoughts-container'));
  if (contents.length !== 1) return state;
  const content = contents[0];
  const answer = content.querySelector('.markdown-main-panel,.markdown') || content;
  const busy = [model, ...all('[aria-busy=true],.streaming,.is-streaming,[data-is-streaming=true]', model)]
    .some(e => visible(e) && (e.getAttribute('aria-busy') === 'true' || e.matches('.streaming,.is-streaming,[data-is-streaming=true]')));
  // Require a terminal signal belonging to THIS model turn. A stable string
  // or an idle composer on its own also occurs during pauses in streaming.
  const actions = all('message-actions button, .response-container-footer button, button[data-test-id="copy-button"]', model)
    .filter(e => !content.contains(e) && visible(e) && enabled(e));
  const finished = actions.some(e => /copy|feedback|good response|bad response|thumb|复制|複製|赞同|不赞同|喜欢|評價|有幫助/i.test(
    [label(e), e.getAttribute('data-test-id'), e.className, icon(e)].join(' '))) ||
    model.matches('.response-complete,[data-is-streaming=false]') ||
    Boolean(model.querySelector('.response-container.response-complete'));
  state.done = Boolean(finished && !stop && !busy);
  if (state.done) state.answer = answer.innerText.trim();
  return state;
}
