'use strict'

// ─── Config ───────────────────────────────────────────────────────────────────
const API = '/api/v1'
const WS_PROTO = location.protocol === 'https:' ? 'wss:' : 'ws:'
const WS_ORIGIN = `${WS_PROTO}//${location.host}`

const PALETTE_COLORS = {
  '#1e1e1e': 'Black', '#868e96': 'Grey',   '#e03131': 'Red',    '#f08c00': 'Orange', '#2f9e44': 'Green', '#099268': 'Teal',
  '#0c8599': 'Cyan',  '#1971c2': 'Blue',   '#9c36b5': 'Purple', '#c2255c': 'Pink',   '#ffffff': 'White',
}
const FILL_COLORS = {
  'transparent': 'No fill', '#ffffff': 'White', '#e9ecef': 'Grey', '#ffc9c9': 'Red',    '#ffd8a8': 'Orange', '#ffd43b': 'Yellow',
  '#b2f2bb': 'Green',       '#96f2d7': 'Teal',  '#a5d8ff': 'Blue', '#d0bfff': 'Purple', '#fcc2d7': 'Pink',
}
// Which style controls each tool uses
const TOOL_PROPS = {
  select: [], pan: [], comment: [], pen: ['color', 'strokeWidth', 'opacity'], marker: ['color', 'markerWidth'], eraser: ['eraserWidth'],
  rect: ['color', 'fill', 'strokeWidth', 'opacity', 'snap'], ellipse: ['color', 'fill', 'strokeWidth', 'opacity', 'snap'],
  line: ['color', 'strokeWidth', 'opacity', 'snap'], arrow: ['color', 'strokeWidth', 'opacity', 'snap'], text: ['color', 'textSize', 'opacity'],
}
const SIZE_RANGE = { strokeWidth: [1, 40], markerWidth: [4, 80], eraserWidth: [10, 120], textSize: [8, 160] }
const SHAPES = ['rect', 'ellipse', 'line', 'arrow']
const TOOL_KEYS = {
  v:'select', s:'select', h:'pan', p:'pen', m:'marker', e:'eraser',
  r:'rect', o:'ellipse', l:'line', a:'arrow', t:'text', c:'comment',
}
const CURSOR_COLORS = ['#e03131','#1971c2','#2f9e44','#f08c00','#9c36b5','#099268']

// ─── State ────────────────────────────────────────────────────────────────────
const S = {
  userId: null, username: null, hasPassword: true, linked: [],
  allowSignup: false, providers: [],
  sent: new Set(),   // ids of events made in this tab
  boardId: null, boardTitle: null, slug: null, owned: false, lastSeq: 0,
  role: null, agent: false,   // what we may do on this board
  elements: new Map(),
  cam: { x: 0, y: 0, scale: 1 },
  tool: 'pen', color: '#1e1e1e', strokeWidth: 3, markerWidth: 18, eraserWidth: 24, textSize: 20,
  opacity: 1.0, fill: 'transparent',
  lock: false,       // keep a shape or text tool on after using it
  drawing: false, panning: false, panStart: null,
  pts: [], shapeStart: null, currentId: null, grid: localStorage.getItem('wb_grid') === '1', snap: false, mods: { shift: false, alt: false }, lastPt: null,
  ws: null, wsReady: false,
  undoStack: [],   // [{type:'create'|'delete'|'move'|'change', ...}]
  redoStack: [],
  cursorColors: new Map(),
  spaceDown: false,
  // select tool
  selected: new Set(),
  textTap: false,
  selectDrag: null,  // moving: { ids, lastWx, lastWy, totalDx, totalDy, moving, narrow }
  resize: null,      // { handle, box, from, orig: element_id → state }
  marquee: null,     // { from, to, base }
  erase: null,       // { last, pieces: element_id → what is left of it, kept: ids we may not erase }
  editing: null,     // element_id of the text being edited
}

// ─── DOM ──────────────────────────────────────────────────────────────────────
const $ = id => document.getElementById(id)
const bgCvs   = $('cv-bg'),   bgCtx   = bgCvs.getContext('2d')
const mainCvs = $('cv-main'), mainCtx = mainCvs.getContext('2d')
const overCvs = $('cv-over'), overCtx = overCvs.getContext('2d')
const cvArea  = $('cv')

// ─── Auth / API ───────────────────────────────────────────────────────────────
// The session is a cookie that scripts cannot read; the server tells us who we are
async function initAuth() {
  const me = await apiFetch('GET', '/auth/me')
  S.allowSignup = me.allow_signup
  S.providers = me.providers
  for (const p of S.providers) $('login-providers').append(providerBtn(p, 'Continue with ' + p.name, false))
  $('login-or').hidden = !S.providers.length

  const result = takeAuthResult()
  if (me.user) {
    setUser(me.user)
    if (result) { showAccount(); showAccountMsg(AUTH_RESULTS[result], result === 'linked') }
    return
  }
  const signedIn = requireLogin()
  if (result) $('login-err').textContent = AUTH_RESULTS[result]
  await signedIn
}

// What the server reports in ?auth= after a visit to Google or another provider
const AUTH_RESULTS = {
  'linked':      'Connected. You can now use it to sign in.',
  'taken':       'That account is already connected to a different whiteboard account, or yours already has one connected.',
  'cancelled':   'Sign-in was cancelled.',
  'expired':     'That sign-in took too long or was started in another browser. Try again.',
  'not-invited': 'That account has no access yet. Ask the administrator to invite you.',
  'disabled':    'This account has been turned off. Ask a site admin.',
  'failed':      'Sign-in did not work. Try again, or use your password.',
}

function takeAuthResult() {
  const result = new URLSearchParams(location.search).get('auth')
  if (result === null) return null
  history.replaceState(null, '', location.pathname + location.hash)
  return Object.hasOwn(AUTH_RESULTS, result) ? result : null
}

const GOOGLE_LOGO = '<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>'

function providerBtn(provider, label, link) {
  const b = make('button', 'btn btn-block provider-btn')
  b.type = 'button'
  if (provider.id === 'google') b.innerHTML = GOOGLE_LOGO
  b.append(make('span', '', label))
  b.addEventListener('click', () => {
    const query = new URLSearchParams({ board: location.hash.slice(1), ...(link && { link: 'true' }) })
    location.href = `${API}/auth/oauth/${provider.id}/start?${query}`
  })
  return b
}

function setUser(user) {
  if (S.userId && S.userId !== user.id) { location.reload(); return }   // someone else signed in
  S.userId = user.id; S.username = user.username
  S.hasPassword = user.has_password; S.linked = user.linked; S.isAdmin = !!user.is_admin
  $('account-admin').hidden = !S.isAdmin
  $('btn-account').hidden = false
  $('btn-account').textContent = user.username[0].toUpperCase()
  $('btn-account').title = 'Signed in as ' + user.username
  loadBilling()
}

// ─── Plan ─────────────────────────────────────────────────────────────────────
// What the account's plan allows, shown in the account dialog and under the chat.
// Prices match the Stripe prices the payment links use.
const PLAN_NAMES = { free: 'Free', pro: 'Pro', team: 'Team' }
const PLAN_OFFERS = [
  ['pro_yearly', 'Pro · $48 a year'], ['pro_monthly', 'Pro · $5 a month'],
  ['team_yearly', 'Team · $84 per editor a year'], ['team_monthly', 'Team · $9 per editor a month'],
]

async function loadBilling() {
  try { S.billing = await apiFetch('GET', '/billing') } catch { return }
  renderQuota(); renderPlan()
}

function setUsage(usage) {
  if (!S.billing) return
  S.billing.usage = usage
  renderQuota(); renderPlan()
}

function renderQuota() {
  const b = S.billing, q = $('chat-quota')
  q.hidden = !b || !CHAT_ON || b.usage.unlimited
  if (q.hidden) return
  const u = b.usage, left = Math.max(0, u.chat_limit - u.chats), out = !left || u.tokens >= u.token_limit
  $('chat-quota-text').textContent = out ? 'No AI chats left this month.'
    : `${left} of ${u.chat_limit} AI chats left this month.`
  q.classList.toggle('low', out || left <= 5)
  $('chat-upgrade').hidden = b.plan === 'team' || !Object.keys(b.links).length
}

function renderPlan() {
  const b = S.billing
  $('account-plan').hidden = !b
  if (!b) return
  const u = b.usage, paid = b.plan !== 'free'
  $('plan-name').textContent = PLAN_NAMES[b.plan] + ' plan'
  $('plan-until').textContent = paid && b.plan_until ? `· renews or ends ${new Date(b.plan_until).toLocaleDateString()}` : ''
  const spend = b.site_spend == null ? '' : ` The site has spent $${b.site_spend.toFixed(2)} on AI this month`
    + (b.site_budget ? ` of its $${b.site_budget} limit.` : '.')
  $('plan-usage').textContent = u.unlimited ? 'AI chats: no limit for site admins.' + spend
    : `${u.chats} of ${u.chat_limit} AI chats used this month, and ${Math.min(100, Math.round(100 * u.tokens / u.token_limit))}% of the token allowance.`
  const offers = PLAN_OFFERS.filter(([k]) => b.links[k] && b.plan !== 'team' && !(b.plan === 'pro' && k.startsWith('pro')))
  $('plan-upgrade').replaceChildren(...(offers.length ? [make('p', 'modal-sub', 'Upgrade for more AI chats and storage:')] : []),
    ...offers.map(([k, label]) => Object.assign(make('a', 'btn btn-block', label), { href: b.links[k] })))
  $('plan-manage').hidden = !(paid && b.portal_url)
  if (b.portal_url) $('plan-manage').href = b.portal_url
}

// Back from paying: Stripe tells the server separately, usually within seconds
async function welcomeUpgrade() {
  const params = new URLSearchParams(location.search)
  if (!params.has('upgraded')) return
  params.delete('upgraded')
  history.replaceState(null, '', location.pathname + (params.size ? '?' + params : '') + location.hash)
  showNotice('Thank you for upgrading! Your plan changes as soon as Stripe confirms the payment.')
  await loadBilling()
  for (let i = 0; i < 10 && S.billing?.plan === 'free'; i++) {
    await new Promise(r => setTimeout(r, 3000))
    await loadBilling()
  }
  if (S.billing && S.billing.plan !== 'free') showNotice(`You are now on the ${PLAN_NAMES[S.billing.plan]} plan.`, false, true)
}

// Shows the sign-in form and resolves once someone has signed in
let loginPending = null
function requireLogin() {
  loginPending ??= new Promise(done => {
    showLoginMode(false)
    $('login').showModal()
    $('login-form').onsubmit = async e => {
      e.preventDefault()
      const signup = $('login').dataset.mode === 'signup'
      $('login-err').textContent = ''
      $('login-submit').disabled = true
      try {
        const user = await apiFetch('POST', signup ? '/auth/signup' : '/auth/login', {
          username: $('login-user').value, password: $('login-pass').value,
        })
        $('login-form').reset()
        loginPending = null
        $('login').close()
        setUser(user)
        done()
      } catch (err) {
        $('login-err').textContent = err.status ? err.message : 'Could not reach the server. Try again.'
      } finally {
        $('login-submit').disabled = false
      }
    }
  })
  return loginPending
}

function showLoginMode(signup) {
  $('login').dataset.mode = signup ? 'signup' : 'login'
  $('login-title').textContent  = signup ? 'Create an account' : 'Sign in'
  $('login-submit').textContent = signup ? 'Create account' : 'Sign in'
  $('login-hint').textContent   = signup ? 'Use a password of at least 10 characters.' : ''
  $('login-pass').autocomplete  = signup ? 'new-password' : 'current-password'
  $('login-switch').textContent = signup ? 'I already have an account' : 'Create an account'
  $('login-switch').hidden = !S.allowSignup
  $('login-err').textContent = ''
}

function showAccount() {
  $('account-name').textContent = S.username
  $('account-form').reset()
  showAccountMsg('', true)
  $('account-password').hidden = $('account-password').disabled = !S.hasPassword
  $('account-providers').replaceChildren(...S.providers.map(p =>
    S.linked.includes(p.id) ? make('p', 'modal-sub', `Connected to ${p.name}`)
                            : providerBtn(p, 'Connect ' + p.name, true)))
  renderPlan()
  $('account').showModal()
  loadBilling()
}

function showAccountMsg(text, good) {
  $('account-msg').className = good ? 'form-ok' : 'form-err'
  $('account-msg').textContent = text
}

function initAccount() {
  // Browsers let a second Esc close any dialog, so open it again until someone has signed in
  $('login').addEventListener('cancel', e => e.preventDefault())
  $('login').addEventListener('close', () => { if (loginPending) $('login').showModal() })
  $('login-switch').addEventListener('click', () => showLoginMode($('login').dataset.mode !== 'signup'))

  $('btn-account').addEventListener('click', showAccount)
  $('chat-upgrade').addEventListener('click', showAccount)
  $('account-admin').addEventListener('click', () => { $('account').close(); openAdmin() })
  $('account-form').addEventListener('submit', async e => {
    e.preventDefault()
    try {
      await apiFetch('POST', '/auth/password', {
        current_password: $('account-old').value, new_password: $('account-new').value,
      })
      $('account-form').reset()
      showAccountMsg('Password changed. Other devices have been signed out.', true)
    } catch (err) { showAccountMsg(err.message, false) }
  })
  $('account-signout').addEventListener('click', async () => {
    try {
      await apiFetch('POST', '/auth/logout')
      location.href = '/'
    } catch (err) { showAccountMsg('Could not sign out: ' + err.message, false) }
  })
  for (const b of document.querySelectorAll('dialog [data-close]'))
    b.addEventListener('click', () => b.closest('dialog').close())
}

async function apiFetch(method, path, body, { timeout } = {}) {
  const res = await fetch(API + path, {
    method, headers: { 'Content-Type': body instanceof Blob ? body.type : 'application/json' },
    signal: timeout ? AbortSignal.timeout(timeout) : undefined,
    body: body && !(body instanceof Blob) ? JSON.stringify(body) : body,
  })
  if (res.status === 401 && !path.startsWith('/auth/')) {
    await requireLogin()   // the session has ended; carry on once signed in again
    return apiFetch(method, path, body, { timeout })
  }
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw Object.assign(new Error(e?.error?.message || `HTTP ${res.status}`),
      { status: res.status, code: e?.error?.code, details: e?.error?.details })
  }
  return res.status === 204 ? null : res.json()
}

// ─── Saving ───────────────────────────────────────────────────────────────────
// Changes are sent one batch at a time, in order, and retried until they are saved.
// Each event has its own id, so the server ignores one that had already arrived.
const saves = { queue: [], sending: false, tries: 0, timer: null, lost: 0, reason: '' }

const postEvent = ev => postEvents([ev])

// Resolves once the events are saved, or have been refused for good
function postEvents(evs) {
  if (!S.boardId || !evs.length) return Promise.resolve()
  const boardId = S.boardId, batches = []
  for (let i = 0; i < evs.length; i += 500) {
    const events = evs.slice(i, i + 500).map(ev => ({ id: newId('evt_'), ...ev }))
    for (const ev of events) S.sent.add(ev.id)
    batches.push(new Promise(done => saves.queue.push({ boardId, events, done })))
  }
  // While waiting to retry, let the timer decide when to try again
  if (!saves.timer) sendSaves()
  else showSaveState()
  return Promise.all(batches)
}

async function sendSaves() {
  clearTimeout(saves.timer); saves.timer = null
  if (saves.sending) return
  saves.sending = true
  while (saves.queue.length) {
    const { boardId, events, done } = saves.queue[0]
    try {
      await apiFetch('POST', `/whiteboards/${boardId}/events`, { events }, { timeout: 20000 })
    } catch (e) {
      console.error('save failed', e)
      const refused = e.status >= 400 && e.status < 500 && ![401, 408, 429].includes(e.status)
      if (!refused) {
        saves.tries++
        saves.timer = setTimeout(sendSaves, Math.min(15000, 1000 * 2 ** (saves.tries - 1)))
        break
      }
      saves.lost += events.length   // trying again would not help
      saves.reason = e.message
    }
    saves.queue.shift()
    saves.tries = 0
    done()
  }
  saves.sending = false
  showSaveState()
}

function showSaveState() {
  const waiting = saves.tries ? saves.queue.reduce((n, b) => n + b.events.length, 0) : 0
  const count = n => `${n} change${n === 1 ? '' : 's'}`
  $('save-bar').hidden = !waiting && !saves.lost
  $('save-bar').classList.toggle('error', !waiting)
  $('save-msg').textContent = waiting ? `${count(waiting)} not saved yet. Retrying…`
                                      : `${count(saves.lost)} could not be saved: ${saves.reason}`
  $('save-btn').textContent = waiting ? 'Retry now' : 'Dismiss'
}

// Give pending changes to a board a moment to arrive before its saved state is read
async function settleSaves(boardId) {
  for (let i = 0; i < 50 && saves.queue.some(b => b.boardId === boardId); i++) {
    if (saves.timer) sendSaves()
    await new Promise(r => setTimeout(r, 100))
  }
}

function snapshotEl(eid) {
  const el = S.elements.get(eid)
  if (!el) return null
  return { ...el, data: JSON.parse(JSON.stringify(el.data)) }
}

function pushAction(action) {
  finishEdit()
  S.undoStack.push(action)
  S.redoStack = []          // new action invalidates redo history
  syncUI()
}

function applyMoveLocally(element_ids, dx, dy) {
  for (const eid of element_ids) {
    const el = S.elements.get(eid); if (!el) continue
    const d = el.data
    if (d.points) d.points = d.points.map(([x, y]) => [x + dx, y + dy])
    else { d.x = (d.x || 0) + dx; d.y = (d.y || 0) + dy }
  }
}

// ─── WebSocket ────────────────────────────────────────────────────────────────
function connectWS(boardId, again = false) {
  if (S.ws) { try { S.ws.close() } catch(_){} S.ws = null }
  setDot('connecting')

  const ws = new WebSocket(`${WS_ORIGIN}${API}/whiteboards/${boardId}/ws`)
  S.ws = ws

  ws.onopen = () => {
    if (saves.timer) sendSaves()   // the server is back
    ws.send(JSON.stringify({ type: 'subscribe', since_seq: S.lastSeq, role: S.role, can_use_agent: S.agent }))
    setDot('online')
    S.wsReady = true
    loadComments()
    // Our role may have changed while we were away
    if (again) apiFetch('GET', `/whiteboards/${boardId}`).then(wb => { if (S.ws === ws) accessChanged(wb) }).catch(() => {})
  }
  ws.onclose = async e => {
    if (S.ws !== ws) return   // already replaced by a newer connection
    S.wsReady = false
    setDot('offline')
    if (e.code === 4004) { leaveBoard('This board was deleted or is no longer shared with you.'); return }
    if (e.code === 4001) await requireLogin()
    else await new Promise(r => setTimeout(r, 3000))
    if (S.ws === ws) connectWS(boardId, true)
  }
  ws.onerror = () => setDot('offline')
  ws.onmessage = e => {
    if (S.ws !== ws) return   // late news about a board we have left
    const msg = JSON.parse(e.data)
    if (msg.type === 'ping') {
      ws.send(JSON.stringify({ type: 'pong' }))
    } else if (msg.type === 'event') {
      const ev = msg.event
      // skip events from this tab (already applied); our other tabs and devices still count
      if (!S.sent.has(ev.id)) {
        applyEvent(ev)
        renderAll()
      }
      S.lastSeq = Math.max(S.lastSeq, ev.seq)
    } else if (msg.type === 'cursor.move') {
      showRemoteCursor(msg.conn, msg.name, msg.x, msg.y)
    } else if (msg.type === 'comments.changed') {
      loadComments()
    } else if (msg.type === 'access') {
      accessChanged(msg)
    } else if (msg.type === 'error') {
      console.error('server refused a message', msg.error)
    }
  }
}

// ─── What we may do here ──────────────────────────────────────────────────────
// The server enforces all of this; here it only decides what to offer
const canEdit = () => !S.boardId || S.role === 'owner' || S.role === 'editor'
const canComment = () => !!S.boardId && S.role !== 'viewer'
const canDelete = el => S.role === 'owner' || el.created_by === S.userId

function accessChanged({ role, can_use_agent }) {
  if (role === S.role && can_use_agent === S.agent) return
  const was = S.role
  loadBoard(S.boardId, true).then(() => {
    const now = { viewer: 'only view', commenter: 'comment on', editor: 'edit' }[S.role]
    if (S.role !== was && now) showNotice(`You can now ${now} this board.`, false, true)
  })
}

function showAccess() {
  const viewing = !canEdit(), was = document.body.classList.contains('read-only')
  document.body.classList.toggle('read-only', viewing)
  document.body.classList.toggle('no-agent', !S.agent)
  document.body.classList.toggle('can-comment', canComment())
  if (S.tool === 'comment' && !canComment()) selectTool('pan')
  if (viewing !== was) { closePopups(); selectTool(viewing ? 'pan' : 'pen') }
}

const explainKept = n => showNotice(`${n === 1 ? 'An item was' : n + ' items were'} left alone: only the board’s owner can delete other people’s work.`, true)

// ─── Apply server events to local element map ─────────────────────────────────
function applyEvent(ev) {
  const { type: t, payload: p, ts, seq } = ev
  S.lastSeq = Math.max(S.lastSeq, seq ?? 0)

  if (t === 'element.create') {
    const eid = p.element_id; if (!eid) return
    if (S.elements.has(eid)) {
      const existing = S.elements.get(eid)
      if (existing.deleted) {
        // redo-create: restore the element with fresh data
        existing.deleted = false
        existing.data = { ...p.data }
        existing.z_index = p.z_index ?? existing.z_index
        existing.seq = seq
      } else {
        existing.seq = seq
      }
      return
    }
    S.elements.set(eid, {
      element_id: eid, type: p.type || 'stroke', created_by: ev.client_id === 'ai-artist' ? p.created_by : ev.client_id,
      created_at: ts, updated_at: ts,
      deleted: false, z_index: p.z_index ?? topZ(),
      data: { ...p.data }, seq,
    })
  } else if (t === 'element.update') {
    const el = S.elements.get(p.element_id); if (!el) return
    el.updated_at = ts
    if ('z_index' in p) el.z_index = p.z_index
    if ('data' in p) el.data = { ...el.data, ...p.data }
  } else if (t === 'element.delete') {
    for (const eid of (p.element_ids || [p.element_id]).filter(Boolean)) {
      const el = S.elements.get(eid)
      if (el) { el.deleted = true; el.updated_at = ts }
    }
  } else if (t === 'element.move') {
    const { element_ids = [], dx = 0, dy = 0 } = p
    for (const eid of element_ids) {
      const el = S.elements.get(eid); if (!el) continue
      const d = el.data
      if (d.points) d.points = d.points.map(([x, y]) => [x + dx, y + dy])
      else { d.x = (d.x || 0) + dx; d.y = (d.y || 0) + dy }
      el.updated_at = ts
    }
  } else if (t === 'element.reorder') {
    for (const { element_id, z_index } of (p.changes || [])) {
      const el = S.elements.get(element_id)
      if (el) { el.z_index = z_index; el.updated_at = ts }
    }
  } else if (t === 'whiteboard.update') {
    if (p.title) setBoardTitle(p.title)
    if (p.visibility) S.visibility = p.visibility
  }
}

// crypto.randomUUID is missing on plain-http pages, e.g. a phone opening the server by IP
function newId(prefix = 'el-') {
  return prefix + [...crypto.getRandomValues(new Uint8Array(16))].map(b => b.toString(16).padStart(2, '0')).join('')
}

function addLocal(eid, type, z_index, data) {
  S.elements.set(eid, {
    element_id: eid, type, created_by: S.userId,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
    deleted: false, z_index, data: { ...data }, seq: null,
  })
}

// ─── Rendering ────────────────────────────────────────────────────────────────
// Canvases have one pixel per screen pixel; everything is drawn in CSS pixels
let dpr = 1
const viewSize = () => [cvArea.offsetWidth, cvArea.offsetHeight]

function clearCtx(ctx, cvs) {
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, cvs.width, cvs.height)
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
}

function applyCam(ctx) {
  ctx.translate(S.cam.x, S.cam.y)
  ctx.scale(S.cam.scale, S.cam.scale)
}

// Dots go on forever, spreading out as you zoom so they never crowd or thin out
function renderBg() {
  clearCtx(bgCtx, bgCvs)
  const [w, h] = viewSize()
  bgCtx.fillStyle = '#ffffff'
  bgCtx.fillRect(0, 0, w, h)
  let gs = 24 * S.cam.scale
  while (gs < 18) gs *= 2
  while (gs > 72) gs /= 2
  const x0 = ((S.cam.x % gs) + gs) % gs, y0 = ((S.cam.y % gs) + gs) % gs
  if (S.grid) {   // lines, every fourth a little darker
    const big = gs * 4, bx = ((S.cam.x % big) + big) % big, by = ((S.cam.y % big) + big) % big
    for (const [step, sx, sy, color] of [[gs, x0, y0, '#eceef2'], [big, bx, by, '#dcdfe5']]) {
      bgCtx.fillStyle = color
      for (let x = sx; x < w; x += step) bgCtx.fillRect(Math.round(x), 0, 1, h)
      for (let y = sy; y < h; y += step) bgCtx.fillRect(0, Math.round(y), w, 1)
    }
    return
  }
  bgCtx.fillStyle = '#d4d6dc'
  for (let x = x0; x < w; x += gs)
    for (let y = y0; y < h; y += gs) bgCtx.fillRect(x - 0.75, y - 0.75, 1.5, 1.5)
}

// With the grid on, places snap to it
const GRID = 24
const snap = v => S.grid ? Math.round(v / GRID) * GRID : v

function setGrid(on) {
  S.grid = on
  localStorage.setItem('wb_grid', on ? '1' : '0')
  $('btn-grid').setAttribute('aria-pressed', on)
  renderBg()
}

const liveEls = () => [...S.elements.values()].filter(el => !el.deleted)
const topZ = () => [...S.elements.values()].reduce((z, el) => Math.max(z, el.z_index + 1), 0)
const inView = (b, pad = 0) => {
  const [w, h] = viewSize(), { x, y, scale } = S.cam
  return (b.x - pad) * scale + x < w && (b.x + b.w + pad) * scale + x > 0
      && (b.y - pad) * scale + y < h && (b.y + b.h + pad) * scale + y > 0
}

function renderAll() {
  clearCtx(mainCtx, mainCvs)
  mainCtx.save()
  applyCam(mainCtx)
  const els = liveEls().sort((a, b) => a.z_index - b.z_index)
  let shown = 0, drawable = 0
  for (const el of els) {
    const b = elBounds(el)
    if (!b) continue
    drawable++
    if (!inView(b, 4 * (el.data.style?.width ?? el.data.width ?? 2))) continue   // room for arrow heads
    shown++
    if (el.element_id === S.editing) continue   // the text box stands in for it
    const left = S.erase?.pieces.get(el.element_id)
    if (left) for (const points of left) renderEl(mainCtx, { ...el, data: { ...el.data, points } })
    else renderEl(mainCtx, el)
  }
  mainCtx.restore()
  $('btn-export').disabled = !els.length
  $('btn-back').hidden = !drawable || shown > 0
  syncUI()
}

// Call after moving or zooming the view
function viewChanged() {
  renderBg(); renderAll(); drawSelectionOverlay()
  $('zoom-lbl').textContent = Math.round(S.cam.scale * 100) + '%'
  textBox?.place()
  for (const el of $('cursors').children) placeCursor(el)
  for (const pin of $('pins').children) placeCursor(pin)
}

function clearOver() { clearCtx(overCtx, overCvs); syncUI() }

function selectedLive() {
  return [...S.selected].filter(eid => S.elements.has(eid) && !S.elements.get(eid).deleted)
}

function deleteSelected() {
  finishEdit()
  const ids = selectedLive(), element_ids = ids.filter(eid => canDelete(S.elements.get(eid)))
  if (element_ids.length) {
    pushAction({ type: 'delete', snapshots: element_ids.map(snapshotEl) })
    for (const eid of element_ids) S.elements.get(eid).deleted = true
    postEvent({ type: 'element.delete', payload: { element_ids } })
  }
  S.selected = new Set(ids.filter(eid => !element_ids.includes(eid)))
  if (S.selected.size) explainKept(S.selected.size)
  renderAll(); drawSelectionOverlay()
}

function renderEl(ctx, el) {
  ctx.save()
  ctx.globalAlpha = el.data.opacity ?? 1.0
  if (el.type === 'stroke') drawStroke(ctx, el.data)
  else if (el.type === 'shape')  drawShape(ctx, el.data)
  else if (el.type === 'text')   drawText(ctx, el.data)
  else if (el.type === 'image')  drawPicture(ctx, el.data)
  ctx.restore()
}

function drawStroke(ctx, d) {
  if (!d.points?.length) return
  ctx.strokeStyle = d.color || '#1e1e1e'
  ctx.lineWidth   = d.width || 2
  ctx.lineCap = ctx.lineJoin = 'round'
  if (d.points.length === 1) {
    ctx.beginPath()
    ctx.arc(d.points[0][0], d.points[0][1], (d.width || 2) / 2, 0, Math.PI * 2)
    ctx.fillStyle = d.color || '#1e1e1e'
    ctx.fill()
    return
  }
  ctx.beginPath()
  ctx.moveTo(d.points[0][0], d.points[0][1])
  for (let i = 1; i < d.points.length; i++) ctx.lineTo(d.points[i][0], d.points[i][1])
  if (d.fill && d.fill !== 'transparent') { ctx.fillStyle = d.fill; ctx.fill() }
  ctx.stroke()
}

function drawShape(ctx, d) {
  const stroke = d.style?.stroke ?? d.color ?? '#1e1e1e'
  const fill   = d.style?.fill
  const lw     = d.style?.width ?? d.width ?? 2
  ctx.strokeStyle = stroke
  ctx.lineWidth   = lw
  ctx.lineCap     = 'round'

  if (d.kind === 'line') {
    ctx.beginPath(); ctx.moveTo(d.x, d.y); ctx.lineTo(d.x + d.w, d.y + d.h); ctx.stroke()
    return
  }
  if (d.kind === 'arrow') { drawArrow(ctx, d.x, d.y, d.x + d.w, d.y + d.h, lw, stroke); return }

  ctx.beginPath()
  if (d.kind === 'rect') {
    ctx.rect(d.x, d.y, d.w, d.h)
  } else if (d.kind === 'ellipse') {
    ctx.ellipse(d.x + d.w / 2, d.y + d.h / 2, Math.abs(d.w / 2), Math.abs(d.h / 2), 0, 0, Math.PI * 2)
  }
  if (fill && fill !== 'transparent') { ctx.fillStyle = fill; ctx.fill() }
  ctx.stroke()
}

// One outline, so a see-through arrow has no darker patch where head and shaft meet
function drawArrow(ctx, x1, y1, x2, y2, lw, color) {
  const hl = Math.max(10, lw * 4), len = Math.hypot(x2 - x1, y2 - y1)
  const bx = len - hl * Math.cos(Math.PI / 6), by = hl / 2
  ctx.save()
  ctx.translate(x1, y1); ctx.rotate(Math.atan2(y2 - y1, x2 - x1))
  ctx.fillStyle = color
  ctx.beginPath()
  ctx.rect(0, -lw / 2, len, lw)
  ctx.moveTo(lw / 2, 0);       ctx.arc(0, 0, lw / 2, 0, Math.PI * 2)
  ctx.moveTo(len + lw / 2, 0); ctx.arc(len, 0, lw / 2, 0, Math.PI * 2)
  ctx.moveTo(len, 0); ctx.lineTo(bx, by); ctx.lineTo(bx, -by); ctx.closePath()
  ctx.fill()
  ctx.restore()
}

function setTextFont(ctx, d) {
  ctx.font = `${d.bold ? 'bold ' : ''}${d.italic ? 'italic ' : ''}${d.size || 18}px ${d.font || 'sans-serif'}`
}

function drawText(ctx, d) {
  if (!d.content) return
  const sz = d.size || 18
  setTextFont(ctx, d)
  ctx.fillStyle = d.color || '#1e1e1e'
  const lh = sz * 1.35
  d.content.split('\n').forEach((line, i) => ctx.fillText(line, d.x, d.y + (i + 1) * lh))
}

// Pictures are fetched when first drawn; a grey box holds their place until then
const pictures = new Map()   // image id → { img, ready, done, tries }

function loadPicture(id) {
  let p = pictures.get(id)
  if (p) return p
  p = { img: new Image(), ready: false, tries: 0 }
  pictures.set(id, p)
  const src = `${API}/whiteboards/${S.boardId}/images/${encodeURIComponent(id)}`
  p.done = new Promise(done => {
    p.img.onload = () => { p.ready = true; done(); if (pictures.get(id) === p) renderAll() }
    p.img.onerror = () => {
      done()
      if (++p.tries < 5) setTimeout(() => { if (pictures.get(id) === p) p.img.src = src + '?try=' + p.tries }, 2000 * p.tries)
    }
  })
  p.img.src = src
  return p
}

function drawPicture(ctx, d) {
  const p = loadPicture(d.image)
  if (p.ready) { ctx.drawImage(p.img, d.x, d.y, d.w, d.h); return }
  ctx.fillStyle = '#e9ecef'
  ctx.fillRect(d.x, d.y, d.w, d.h)
}

// ─── Camera helpers ───────────────────────────────────────────────────────────
function worldPt(e) {
  const r = overCvs.getBoundingClientRect()
  const cx = e.clientX - r.left, cy = e.clientY - r.top
  return [(cx - S.cam.x) / S.cam.scale, (cy - S.cam.y) / S.cam.scale]
}

function cvsPt(wx, wy) {
  return [wx * S.cam.scale + S.cam.x, wy * S.cam.scale + S.cam.y]
}

function doZoom(factor, cx, cy) {
  const prev = S.cam.scale
  S.cam.scale = Math.min(20, Math.max(0.02, prev * factor))
  S.cam.x = cx - (cx - S.cam.x) * (S.cam.scale / prev)
  S.cam.y = cy - (cy - S.cam.y) * (S.cam.scale / prev)
  viewChanged()
}

function zoomCentre(factor) { const [w, h] = viewSize(); doZoom(factor, w / 2, h / 2) }

// ─── Geometry ─────────────────────────────────────────────────────────────────
const measureCtx = document.createElement('canvas').getContext('2d')
const isEraserMark = el => el.data.tool === 'eraser'   // white paint left by the old eraser
const isLine = el => el.type === 'shape' && ['line', 'arrow'].includes(el.data.kind)
const r2 = v => Math.round(v * 100) / 100

function unionBox(boxes) {
  let x = Infinity, y = Infinity, r = -Infinity, b = -Infinity
  for (const k of boxes) { x = Math.min(x, k.x); y = Math.min(y, k.y); r = Math.max(r, k.x + k.w); b = Math.max(b, k.y + k.h) }
  return { x, y, w: r - x, h: b - y }
}

// The box an element's own coordinates span, without line thickness
function geomBox(el) {
  const d = el.data
  if (el.type === 'stroke') return d.points?.length ? unionBox(d.points.map(([x, y]) => ({ x, y, w: 0, h: 0 }))) : null
  if (el.type === 'image') return { x: d.x, y: d.y, w: d.w, h: d.h }
  if (el.type === 'shape' && ['rect', 'ellipse', 'line', 'arrow'].includes(d.kind))
    return { x: Math.min(d.x, d.x + d.w), y: Math.min(d.y, d.y + d.h), w: Math.abs(d.w), h: Math.abs(d.h) }
  if (el.type === 'text') {
    const sz = d.size || 18, lines = String(d.content ?? '').split('\n')
    setTextFont(measureCtx, d)
    return {
      x: d.x, y: d.y, w: Math.max(...lines.map(l => measureCtx.measureText(l).width)),
      h: (lines.length * 1.35 + 0.3) * sz,   // descenders on the last line
    }
  }
  return null
}

function elBounds(el) {
  const b = geomBox(el), d = el.data
  if (!b || el.type === 'text' || el.type === 'image') return b
  const pad = (d.style?.width ?? d.width ?? 2) / 2 + (isLine(el) ? 6 : 0)
  return { x: b.x - pad, y: b.y - pad, w: b.w + pad * 2, h: b.h + pad * 2 }
}

function pointSegDist([px, py], [ax, ay], [bx, by]) {
  const dx = bx - ax, dy = by - ay
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)))
  return Math.hypot(px - ax - t * dx, py - ay - t * dy)
}

function segDist(a, b, c, d) {
  const side = (p, q, r) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))
  if (side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0) return 0
  return Math.min(pointSegDist(a, c, d), pointSegDist(b, c, d), pointSegDist(c, a, b), pointSegDist(d, a, b))
}

function inside([x, y], pts) {
  let odd = false
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, yi] = pts[i], [xj, yj] = pts[j]
    if (yi > y !== yj > y && x < (xj - xi) * (y - yi) / (yj - yi) + xi) odd = !odd
  }
  return odd
}

function outline(el) {
  const d = el.data
  if (el.type === 'stroke') return d.points
  if (isLine(el)) return [[d.x, d.y], [d.x + d.w, d.y + d.h]]
  const { x, y, w, h } = geomBox(el)
  if (d.kind === 'ellipse') return Array.from({ length: 49 }, (_, i) => {
    const a = i * Math.PI / 24
    return [x + w / 2 + Math.cos(a) * w / 2, y + h / 2 + Math.sin(a) * h / 2]
  })
  return [[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]
}

// Does the line from a to b come within r of what is painted?
function touches(el, a, b, r) {
  const box = elBounds(el)
  if (!box || Math.max(a[0], b[0]) < box.x - r || Math.min(a[0], b[0]) > box.x + box.w + r
           || Math.max(a[1], b[1]) < box.y - r || Math.min(a[1], b[1]) > box.y + box.h + r) return false
  const pts = outline(el)
  if ((el.type === 'text' || el.type === 'image' || getFill(el) !== 'transparent') && inside(a, pts)) return true
  if (el.type !== 'text') r += (el.data.style?.width ?? el.data.width ?? 2) / 2
  if (pts.length === 1) return pointSegDist(pts[0], a, b) <= r
  return pts.some((p, i) => i && segDist(a, b, pts[i - 1], p) <= r)
}

// What was clicked: the top painted thing, or else the smallest empty shape around the point
function hitTest(wx, wy, tolPx = 6) {
  const p = [wx, wy], tol = tolPx / S.cam.scale
  const els = liveEls().filter(el => !isEraserMark(el)).sort((a, b) => b.z_index - a.z_index)
  return els.find(el => touches(el, p, p, tol))
    ?? els.filter(el => ['rect', 'ellipse'].includes(el.data.kind) && inside(p, outline(el)))
          .sort((a, b) => Math.abs(a.data.w * a.data.h) - Math.abs(b.data.w * b.data.h))[0] ?? null
}

// ─── Selection frame and resizing ─────────────────────────────────────────────
// Where each handle sits on the frame, as fractions of its width and height
const HANDLES = { nw: [0, 0], n: [.5, 0], ne: [1, 0], e: [1, .5], se: [1, 1], s: [.5, 1], sw: [0, 1], w: [0, .5] }
const HANDLE_CURSORS = { nw: 'nwse-resize', se: 'nwse-resize', ne: 'nesw-resize', sw: 'nesw-resize', n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize' }

function selectionFrame() {
  const els = selectedLive().map(eid => S.elements.get(eid)).filter(geomBox)
  if (!els.length) return null
  if (els.length === 1 && isLine(els[0])) {
    const { x, y, w, h } = els[0].data
    return { els, line: true, handles: [['start', x, y], ['end', x + w, y + h]] }
  }
  const pad = 6 / S.cam.scale, b = unionBox(els.map(elBounds))
  const box = { x: b.x - pad, y: b.y - pad, w: b.w + pad * 2, h: b.h + pad * 2 }
  const uniform = els.length > 1 || ['text', 'image'].includes(els[0].type)   // these keep their proportions
  const handles = Object.entries(HANDLES)
    .filter(([, [fx, fy]]) => fx !== .5 && fy !== .5 || !uniform && (fx === .5 ? box.w : box.h) * S.cam.scale > 48)
    .map(([name, [fx, fy]]) => [name, box.x + box.w * fx, box.y + box.h * fy])
  return { els, box, uniform, handles }
}

function handleAt(wx, wy, touch) {
  const f = selectionFrame()
  if (!f) return null
  const reach = (touch ? 20 : 8) / S.cam.scale
  // Reach less far inwards on small things, so they can still be dragged
  const near = (d, at, side) => Math.abs(d) <= (at === 0 && d < 0 || at === 1 && d > 0 ? reach : Math.min(reach, side / 4))
  return f.handles.find(([name, x, y]) => {
    if (f.line) return Math.hypot(wx - x, wy - y) <= reach
    const [fx, fy] = HANDLES[name]
    return near(wx - x, fx, f.box.w) && near(wy - y, fy, f.box.h)
  })?.[0] ?? null
}

function startResize(handle, from) {
  const { els, uniform } = selectionFrame()
  S.resize = { handle, from, uniform, box: unionBox(els.map(geomBox)), orig: new Map(els.map(el => [el.element_id, elState(el)])) }
}

function moveResize(wx, wy, keepShape) {
  const { handle, from, box: g, orig } = S.resize
  let dx = wx - from[0], dy = wy - from[1]
  if (S.grid) {   // the corner, side or end being dragged lands on the grid
    let px, py
    if (HANDLES[handle]) [px, py] = [g.x + HANDLES[handle][0] * g.w, g.y + HANDLES[handle][1] * g.h]
    else {
      const d = orig.values().next().value.data
      ;[px, py] = handle === 'start' ? [d.x, d.y] : [d.x + d.w, d.y + d.h]
    }
    dx = snap(px + dx) - px; dy = snap(py + dy) - py
  }
  if (!HANDLES[handle]) {
    for (const [eid, { data: d }] of orig)
      setGeometry(eid, handle === 'start' ? { x: d.x + dx, y: d.y + dy, w: d.w - dx, h: d.h - dy } : { w: d.w + dx, h: d.h + dy })
    return
  }
  const [fx, fy] = HANDLES[handle]
  const ax = g.x + (1 - fx) * g.w, ay = g.y + (1 - fy) * g.h   // this side or corner stays put
  const vx = (fx * 2 - 1) * g.w,   vy = (fy * 2 - 1) * g.h
  const least = side => Math.min(1, 4 / S.cam.scale / (side || 1))
  let sx = vx ? Math.max(least(g.w), 1 + dx / vx) : 1
  let sy = vy ? Math.max(least(g.h), 1 + dy / vy) : 1
  if (S.resize.uniform || keepShape && fx !== .5 && fy !== .5) {
    let k = 1 + (dx * vx + dy * vy) / (vx * vx + vy * vy || 1)
    k = Math.max(k, least(Math.max(g.w, g.h)))
    for (const { type, data } of orig.values()) if (type === 'text') k = Math.min(400 / (data.size || 18), Math.max(6 / (data.size || 18), k))
    sx = sy = k
  }
  const X = x => r2(ax + (x - ax) * sx), Y = y => r2(ay + (y - ay) * sy)
  for (const [eid, { type, data: d }] of orig)
    setGeometry(eid, type === 'stroke' ? { points: d.points.map(([x, y]) => [X(x), Y(y)]) }
      : type === 'text' ? { x: X(d.x), y: Y(d.y), size: r2((d.size || 18) * sx) }
      : { x: X(d.x), y: Y(d.y), w: r2(d.w * sx), h: r2(d.h * sy) })
}

function setGeometry(eid, geometry) {
  const el = S.elements.get(eid)
  if (el) el.data = { ...el.data, ...geometry }
}

function drawSelectionOverlay() {
  clearOver()
  const px = 1 / S.cam.scale, f = S.editing ? null : selectionFrame()
  overCtx.save()
  applyCam(overCtx)
  overCtx.strokeStyle = '#5c6bc0'; overCtx.fillStyle = '#fff'
  if (f) {
    overCtx.lineWidth = px
    if (f.els.length > 1) for (const b of f.els.map(elBounds)) overCtx.strokeRect(b.x, b.y, b.w, b.h)
    overCtx.lineWidth = 1.5 * px
    if (f.box) overCtx.strokeRect(f.box.x, f.box.y, f.box.w, f.box.h)
    for (const [, x, y] of f.handles) {
      overCtx.beginPath(); overCtx.arc(x, y, 4.5 * px, 0, Math.PI * 2); overCtx.fill(); overCtx.stroke()
    }
  }
  if (S.marquee) {
    const { from: [x, y], to } = S.marquee
    overCtx.lineWidth = px; overCtx.fillStyle = 'rgba(92,107,192,.12)'
    overCtx.fillRect(x, y, to[0] - x, to[1] - y); overCtx.strokeRect(x, y, to[0] - x, to[1] - y)
  }
  overCtx.restore()
}

// ─── Eraser ───────────────────────────────────────────────────────────────────
// Rubs out the part of a pen line it touches; anything else it touches goes entirely.
// Pictures stay, so notes drawn on one can be erased.
function eraseTo(to) {
  const { last, pieces } = S.erase, r = S.eraserWidth / 2 / S.cam.scale
  for (const el of liveEls()) {
    if (isEraserMark(el) || el.type === 'image') continue
    const d = el.data, left = pieces.get(el.element_id)
    if (!left && !touches(el, last, to, r)) continue
    if (!canDelete(el)) { S.erase.kept.add(el.element_id); continue }
    const line = el.type === 'stroke' && getFill(el) === 'transparent'
    pieces.set(el.element_id, line ? (left ?? [d.points]).flatMap(pts => rubOut(pts, last, to, r + (d.width || 2) / 2)) : [])
  }
  S.erase.last = to
}

// The runs of points that stay further than r from the line a–b
function rubOut(points, a, b, r) {
  const out = []
  let run = [], last = null
  const add = (p, keep) => {
    if (pointSegDist(p, a, b) > r) {
      if (keep || !run.length) run.push(p)
      last = p
      return
    }
    if (run.length && run.at(-1) !== last) run.push(last)
    if (run.length > 1) out.push(run)
    run = []
  }
  points.forEach((q, i) => {
    const p = points[i - 1]
    if (p) {
      // Long segments are cut part way along
      const n = segDist(p, q, a, b) > r ? 1 : Math.min(2000, Math.ceil(Math.hypot(q[0] - p[0], q[1] - p[1]) / Math.max(r / 6, .1)))
      for (let k = 1; k < n; k++) add([r2(p[0] + (q[0] - p[0]) * k / n), r2(p[1] + (q[1] - p[1]) * k / n)], false)
    }
    add(q, true)
  })
  if (run.length > 1) out.push(run)
  return out
}

function finishErase() {
  const changes = []
  for (const [eid, left] of S.erase.pieces) {
    const el = S.elements.get(eid)
    if (!el || el.deleted || left.length === 1 && left[0].length === el.data.points.length) continue
    const before = elState(el)
    changes.push({ element_id: eid, before, after: null })
    for (const points of left) changes.push({ element_id: newId(), before: null, after: { ...before, data: { ...before.data, points } } })
  }
  if (S.erase.kept.size) explainKept(S.erase.kept.size)
  S.erase = null
  record(changes)
  renderAll()
}

function drawEraserRing(e) {
  const r = overCvs.getBoundingClientRect()
  drawSelectionOverlay()
  overCtx.beginPath(); overCtx.arc(e.clientX - r.left, e.clientY - r.top, S.eraserWidth / 2, 0, Math.PI * 2)
  overCtx.fillStyle = 'rgba(255,255,255,.6)'; overCtx.strokeStyle = '#757575'; overCtx.lineWidth = 1
  overCtx.fill(); overCtx.stroke()
}

// ─── Pointer input (mouse, touch, stylus) ─────────────────────────────────────
// One pointer at a time drives the current tool; two fingers pan and zoom.
const ptr = {
  at: null,             // { clientX, clientY } of the mouse while over the canvas
  active: null,         // { id, type, x, y, moved } — the pointer driving the tool
  touches: new Map(),   // pointerId → { x, y } for fingers on the canvas
  pinch: null,          // { ids, x, y, dist }
}
const STRAY_TOUCH_PX = 24   // once a stroke is this long, a second finger is a stray touch

overCvs.addEventListener('pointerdown',   onPointerDown)
overCvs.addEventListener('pointermove',   onPointerMove)
overCvs.addEventListener('pointerup',     e => onPointerEnd(e, false))
overCvs.addEventListener('pointercancel', e => onPointerEnd(e, true))
overCvs.addEventListener('wheel', onWheel, { passive: false })
// Text opens on click, the last event of a tap: any earlier, and the mouse events browsers
// simulate after a touch would land on the new text box and close it
overCvs.addEventListener('click', e => {
  if (S.textTap) {
    S.textTap = false
    const [wx, wy] = worldPt(e)
    if (S.tool === 'comment') { newComment([wx, wy]); return }
    const hit = hitTest(wx, wy, 2)
    if (hit?.type === 'text') openText(hit.data.x, hit.data.y, hit)
    else openText(snap(wx), snap(wy - S.textSize))   // puts the first line at the pointer
  } else if (S.tapped?.again) {
    const el = S.elements.get(S.tapped.eid)
    S.tapped = null
    if (el && !el.deleted) openText(el.data.x, el.data.y, el)
  }
})
overCvs.addEventListener('pointerleave', () => { ptr.at = null; if (S.tool === 'eraser' && !ptr.active) drawSelectionOverlay() })
// Safari reports a trackpad pinch this way; other browsers send Ctrl+wheel
let pinchScale = 1
overCvs.addEventListener('gesturestart', e => { e.preventDefault(); pinchScale = 1 })
overCvs.addEventListener('gesturechange', e => {
  e.preventDefault()
  if (ptr.touches.size) return
  const r = overCvs.getBoundingClientRect()
  doZoom(e.scale / pinchScale, e.clientX - r.left, e.clientY - r.top)
  pinchScale = e.scale
})
// Keep the canvas from taking focus
overCvs.addEventListener('mousedown', e => e.preventDefault())

function onPointerDown(e) {
  if (!S.boardId || e.button !== 0) return
  const touch = e.pointerType === 'touch'
  if (touch) ptr.touches.set(e.pointerId, { x: e.clientX, y: e.clientY })

  // A stylus takes over from a resting palm
  if (e.pointerType === 'pen' && (ptr.pinch || ptr.active?.type === 'touch')) { ptr.pinch = null; cancelGesture() }

  if (ptr.active || ptr.pinch) {
    if (touch && ptr.active?.type === 'touch' && ptr.touches.size === 2
        && (S.panning || ptr.active.moved < STRAY_TOUCH_PX)) {
      cancelGesture()
      startPinch()
    }
    return
  }
  if (touch && ptr.touches.size > 1) return   // fingers left over from a pinch

  S.textTap = false
  finishEdit(); closePopups()
  document.activeElement?.blur()   // commits an open text box and hides the phone keyboard
  try { overCvs.setPointerCapture(e.pointerId) } catch (_) {}
  ptr.active = { id: e.pointerId, type: e.pointerType, x: e.clientX, y: e.clientY, moved: 0 }
  onDown(e)
}

function onPointerMove(e) {
  if (ptr.touches.has(e.pointerId)) ptr.touches.set(e.pointerId, { x: e.clientX, y: e.clientY })
  ptr.at = e.pointerType === 'mouse' ? { clientX: e.clientX, clientY: e.clientY } : null
  if (ptr.pinch) { movePinch(); return }
  const a = ptr.active
  if (a ? a.id !== e.pointerId : e.pointerType === 'touch') return
  if (a) a.moved = Math.max(a.moved, Math.hypot(e.clientX - a.x, e.clientY - a.y))
  onMove(e)
}

function onPointerEnd(e, cancelled) {
  ptr.touches.delete(e.pointerId)
  if (ptr.pinch?.ids.includes(e.pointerId)) ptr.pinch = null
  if (ptr.active?.id !== e.pointerId) return
  if (cancelled) { cancelGesture(); return }
  ptr.active = null
  onUp(e)
}

// Abandon whatever the active pointer was doing, without saving it
function cancelGesture() {
  ptr.active = null
  if (S.selectDrag) applyMoveLocally(S.selectDrag.ids, -S.selectDrag.totalDx, -S.selectDrag.totalDy)
  if (S.resize) for (const [eid, { data }] of S.resize.orig) setGeometry(eid, data)
  if (S.marquee) S.selected = S.marquee.base
  S.drawing = S.panning = S.textTap = false
  S.panStart = S.currentId = S.selectDrag = S.resize = S.marquee = S.erase = S.tapped = null
  renderAll(); drawSelectionOverlay()
}

function pinchState(ids) {
  const [a, b] = ids.map(id => ptr.touches.get(id))
  const r = overCvs.getBoundingClientRect()
  return {
    ids, x: (a.x + b.x) / 2 - r.left, y: (a.y + b.y) / 2 - r.top,
    dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
  }
}

function startPinch() { ptr.pinch = pinchState([...ptr.touches.keys()]) }

function movePinch() {
  const from = ptr.pinch, to = ptr.pinch = pinchState(from.ids)
  S.cam.x += to.x - from.x
  S.cam.y += to.y - from.y
  doZoom(to.dist / from.dist, to.x, to.y)
}

function onDown(e) {
  if (S.spaceDown || S.tool === 'pan') {
    S.panning  = true
    S.panStart = { mx: e.clientX, my: e.clientY, cx: S.cam.x, cy: S.cam.y }
    overCvs.style.cursor = 'grabbing'
    return
  }

  if (S.tool === 'text' || S.tool === 'comment') { S.textTap = true; return }

  const [wx, wy] = worldPt(e)
  if (S.tool === 'select') { downSelect(e, wx, wy); return }

  if (S.tool === 'eraser') {
    S.erase = { last: [wx, wy], pieces: new Map(), kept: new Set() }
    eraseTo([wx, wy]); renderAll(); drawEraserRing(e)
    return
  }

  S.drawing   = true
  S.currentId = newId()
  if (SHAPES.includes(S.tool)) { S.shapeStart = [snap(wx), snap(wy)]; S.lastPt = [wx, wy]; S.mods = { shift: e.shiftKey, alt: e.altKey } }
  else S.pts = [[wx, wy]]
}

function downSelect(e, wx, wy) {
  const touch = e.pointerType === 'touch'
  const handle = handleAt(wx, wy, touch)
  if (handle) { S.tapped = null; startResize(handle, [wx, wy]); return }

  const box = selectionFrame()?.box
  const inFrame = box && wx >= box.x && wx <= box.x + box.w && wy >= box.y && wy <= box.y + box.h
  const hit = hitTest(wx, wy, touch ? 14 : 6)
  const eid = hit?.element_id, had = S.selected.has(eid)
  S.tapped = hit?.type === 'text' ? { eid, time: e.timeStamp, again: S.tapped?.eid === eid && e.timeStamp - S.tapped.time < 450 } : null

  if (hit && e.shiftKey && had) { S.selected.delete(eid); drawSelectionOverlay(); return }
  if (hit || inFrame && !e.shiftKey) {
    if (hit && !had) { if (!e.shiftKey) S.selected.clear(); S.selected.add(eid) }
    S.selectDrag = {
      ids: selectedLive(), lastWx: wx, lastWy: wy, totalDx: 0, totalDy: 0, rawDx: 0, rawDy: 0, moving: false,
      box: (b => b.length ? unionBox(b) : null)(selectedLive().map(eid => geomBox(S.elements.get(eid))).filter(Boolean)),
      narrow: !e.shiftKey && (had || !hit) ? eid ?? '' : null,   // a click without a drag selects just this
    }
  } else {
    if (!e.shiftKey) S.selected.clear()
    S.marquee = { from: [wx, wy], to: [wx, wy], base: new Set(S.selected) }
  }
  drawSelectionOverlay()
}

function inProgress(tool, wx, wy) {
  if (!SHAPES.includes(tool)) return {
    type: 'stroke',
    data: {
      points: S.pts, color: S.color, width: tool === 'marker' ? S.markerWidth : S.strokeWidth,
      opacity: tool === 'marker' ? 0.35 : S.opacity, tool,
    },
  }
  const { x, y, w, h } = shapeBox(tool, S.shapeStart, wx, wy)
  return {
    type: 'shape',
    data: {
      kind: tool, x, y, w, h, color: S.color, opacity: S.opacity,
      style: { stroke: S.color, fill: S.fill, width: S.strokeWidth },
    },
  }
}

// Shift, or the snap setting: squares, circles, and lines at 45° steps. Alt: from the centre out
const DIRECTIONS = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]]
function shapeBox(tool, [x, y], wx, wy) {
  let dx = snap(wx) - x, dy = snap(wy) - y
  if (S.snap || S.mods.shift) {
    if (tool === 'rect' || tool === 'ellipse') {
      const d = Math.max(Math.abs(dx), Math.abs(dy))
      dx = dx < 0 ? -d : d; dy = dy < 0 ? -d : d
    } else {
      const [ux, uy] = DIRECTIONS[(Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) + 8) % 8]
      const len = Math.hypot(dx, dy) / Math.hypot(ux, uy)
      dx = ux * len; dy = uy * len
    }
  }
  return S.mods.alt ? { x: x - dx, y: y - dy, w: 2 * dx, h: 2 * dy } : { x, y, w: dx, h: dy }
}

function drawShapePreview() {
  clearOver()
  overCtx.save(); applyCam(overCtx)
  renderEl(overCtx, inProgress(S.tool, ...S.lastPt))
  overCtx.restore()
}

// Pressing or letting go of Shift or Alt mid-drag changes the shape at once
function shapeKeys(e) {
  if (!S.drawing || !SHAPES.includes(S.tool) || !['Shift', 'Alt'].includes(e.key)) return
  e.preventDefault()   // Alt alone would focus the browser's menu on some systems
  S.mods = { shift: e.shiftKey, alt: e.altKey }
  drawShapePreview()
}
document.addEventListener('keydown', shapeKeys, true)
document.addEventListener('keyup', shapeKeys, true)

function onMove(e) {
  if (!S.boardId) return
  const [wx, wy] = worldPt(e)

  // Broadcast cursor
  if (S.ws?.readyState === WebSocket.OPEN)
    S.ws.send(JSON.stringify({ type: 'cursor.move', x: wx, y: wy }))

  if (S.panning && S.panStart) {
    S.cam.x = S.panStart.cx + (e.clientX - S.panStart.mx)
    S.cam.y = S.panStart.cy + (e.clientY - S.panStart.my)
    viewChanged()
  } else if (S.resize) {
    moveResize(wx, wy, e.shiftKey)
    renderAll(); drawSelectionOverlay()
  } else if (S.selectDrag) {
    const drag = S.selectDrag
    drag.moving ||= ptr.active.moved >= (e.pointerType === 'touch' ? 6 : 3)   // ignore a shaky click
    if (!drag.moving) return
    let dx = wx - drag.lastWx, dy = wy - drag.lastWy
    drag.lastWx = wx; drag.lastWy = wy
    if (S.grid && drag.box) {   // the selection's top left corner lands on the grid
      drag.rawDx += dx; drag.rawDy += dy
      dx = snap(drag.box.x + drag.rawDx) - drag.box.x - drag.totalDx
      dy = snap(drag.box.y + drag.rawDy) - drag.box.y - drag.totalDy
      if (!dx && !dy) return
    }
    drag.totalDx += dx; drag.totalDy += dy
    applyMoveLocally(drag.ids, dx, dy)
    renderAll(); drawSelectionOverlay()
  } else if (S.marquee) {
    const { from, base } = S.marquee
    S.marquee.to = [wx, wy]
    const x1 = Math.min(from[0], wx), x2 = Math.max(from[0], wx), y1 = Math.min(from[1], wy), y2 = Math.max(from[1], wy)
    S.selected = new Set(base)
    for (const el of liveEls()) {
      const b = geomBox(el)
      if (b && b.x >= x1 && b.y >= y1 && b.x + b.w <= x2 && b.y + b.h <= y2) S.selected.add(el.element_id)
    }
    drawSelectionOverlay()
  } else if (S.erase) {
    eraseTo([wx, wy]); renderAll(); drawEraserRing(e)
  } else if (S.drawing) {
    if (!SHAPES.includes(S.tool)) S.pts.push([wx, wy])
    S.lastPt = [wx, wy]; S.mods = { shift: e.shiftKey, alt: e.altKey }
    drawShapePreview()
  } else if (!S.spaceDown && S.tool === 'select') {
    overCvs.style.cursor = HANDLE_CURSORS[handleAt(wx, wy)] ?? (hitTest(wx, wy) ? 'move' : 'default')
  } else if (!S.spaceDown && S.tool === 'eraser') drawEraserRing(e)
}

function onUp(e) {
  if (S.panning) {
    S.panning = false; S.panStart = null
    overCvs.style.cursor = getCursor(); return
  }
  if (S.textTap) return   // the click that follows opens the text box

  if (S.resize) {
    const { orig } = S.resize
    S.resize = null
    record(changedSince(orig))
    drawSelectionOverlay()
    return
  }
  if (S.selectDrag) {
    const { ids, totalDx: dx, totalDy: dy, moving, narrow } = S.selectDrag
    S.selectDrag = null
    if (moving) {
      S.tapped = null
      pushAction({ type: 'move', element_ids: ids, dx, dy })
      postEvent({ type: 'element.move', payload: { element_ids: ids, dx, dy } })
    } else if (narrow !== null) S.selected = new Set(narrow ? [narrow] : [])
    drawSelectionOverlay()
    return
  }
  if (S.marquee) { S.marquee = null; drawSelectionOverlay(); return }
  if (S.erase) { finishErase(); if (e.pointerType === 'touch') clearOver(); return }

  if (!S.drawing) return
  S.drawing = false
  const eid = S.currentId; S.currentId = null
  const [wx, wy] = worldPt(e)
  clearOver()
  if (S.pts.length === 1) S.pts.push([wx + 0.5, wy + 0.5])
  S.mods = { shift: e.shiftKey, alt: e.altKey }
  const { type, data } = inProgress(S.tool, wx, wy)
  if (type === 'shape' && Math.abs(data.w) < 3 && Math.abs(data.h) < 3) return

  const z_index = topZ()
  addLocal(eid, type, z_index, data)
  pushAction({ type: 'create', snapshot: snapshotEl(eid) })
  postEvent({ type: 'element.create', payload: { element_id: eid, type, z_index, data } })
  if (type === 'shape') afterDraw(eid)
  renderAll()
}

// Back to Select with the new thing selected, ready to adjust
function afterDraw(eid) {
  if (S.lock) return
  selectTool('select')
  S.selected.add(eid)
  drawSelectionOverlay()
}

// Scrolling moves the board; pinching, or scrolling with Ctrl or Cmd, zooms
function onWheel(e) {
  e.preventDefault()
  if (S.panning || ptr.pinch) return
  const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? cvArea.offsetHeight : 1
  let dx = e.deltaX * unit, dy = e.deltaY * unit
  if (e.ctrlKey || e.metaKey) {
    const r = overCvs.getBoundingClientRect()
    doZoom(Math.exp(-Math.max(-10, Math.min(10, dy)) * 0.01), e.clientX - r.left, e.clientY - r.top)
    return
  }
  if (e.shiftKey && !dx) { dx = dy; dy = 0 }
  S.cam.x -= dx; S.cam.y -= dy
  viewChanged()
}

// ─── Text ─────────────────────────────────────────────────────────────────────
let textBox = null   // { place } while typing

// Types new text at a point, or edits el
function openText(x, y, el = null) {
  finishEdit()
  const wrap = $('text-wrap'), input = $('text-in')
  const d = el?.data ?? { size: S.textSize, color: S.color, font: 'sans-serif', opacity: S.opacity }
  const touch = matchMedia('(pointer: coarse)').matches
  S.editing = el?.element_id ?? null
  input.value = d.content ?? ''
  input.style.color = d.color || '#1e1e1e'
  input.style.fontFamily = d.font || 'sans-serif'
  input.style.fontWeight = d.bold ? 'bold' : 'normal'
  input.style.fontStyle  = d.italic ? 'italic' : 'normal'

  // Grows with the text, which sits exactly where it will be drawn
  const place = () => {
    const size = Math.max(touch ? 16 : 10, (d.size || 18) * S.cam.scale)   // below 16px, iOS zooms the whole page
    setTextFont(measureCtx, { ...d, size })
    const { fontBoundingBoxAscent: up, fontBoundingBoxDescent: down } = measureCtx.measureText('x')
    const lines = input.value.split('\n'), [cx, cy] = cvsPt(x, y)
    input.style.fontSize = size + 'px'
    input.style.width  = Math.max(...lines.map(l => measureCtx.measureText(l).width)) + size * 0.6 + 16 + 'px'
    input.style.height = lines.length * size * 1.35 + 10 + 'px'
    wrap.style.left = cx - 8 + 'px'
    wrap.style.top  = cy - 5 + (size * 1.35 - up + down) / 2 + 'px'
  }

  const close = () => {
    input.onblur = input.onkeydown = input.oninput = null
    wrap.style.display = 'none'
    textBox = S.editing = null
    cvArea.scrollTo(0, 0); scrollTo(0, 0)   // undo any scrolling done to reveal the box
    renderAll(); drawSelectionOverlay()
  }

  const commit = () => {
    close()
    const content = input.value.trimEnd()
    if (el) {
      const now = S.elements.get(el.element_id)
      if (!now || now.deleted || content === now.data.content) return   // someone may have deleted it meanwhile
      if (!content.trim() && !canDelete(now)) { explainKept(1); return }
      const before = elState(now)
      record([{ element_id: el.element_id, before, after: content.trim() ? { ...before, data: { ...before.data, content } } : null }])
    } else if (content.trim()) {
      const element_id = newId()
      record([{ element_id, before: null, after: { type: 'text', z_index: topZ(), data: { x, y, content, ...d } } }])
      if (S.tool === 'text') afterDraw(element_id)
    }
  }

  wrap.style.display = 'block'
  textBox = { place }
  place()
  renderAll(); drawSelectionOverlay()
  input.focus()
  if (el) input.select()
  input.oninput = place
  input.onblur = commit
  input.onkeydown = ev => {
    ev.stopPropagation()
    if (ev.isComposing) return
    if (ev.key === 'Escape') close()
    if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); commit() }
  }
}

// ─── Copy and paste ───────────────────────────────────────────────────────────
const CLIP_TYPE = 'application/x-whiteboard'
const paste = { at: '', times: 0 }

// Adds copies of elements, moved by dx, dy, and selects them unless someone is busy drawing or typing
function addCopies(els, dx, dy) {
  let z_index = topZ()
  const changes = els.map(({ type, data }) => {
    const d = structuredClone(data)
    if (d.points) d.points = d.points.map(([x, y]) => [x + dx, y + dy])
    else { d.x += dx; d.y += dy }
    return { element_id: newId(), before: null, after: { type, z_index: z_index++, data: d } }
  })
  if (!ptr.active && !textBox) {
    selectTool('select')
    S.selected = new Set(changes.map(c => c.element_id))
  }
  record(changes)
}

function selectedInOrder() {
  return selectedLive().map(eid => S.elements.get(eid)).filter(geomBox).sort((a, b) => a.z_index - b.z_index)
}

function duplicate() {
  finishEdit()
  const els = selectedInOrder()
  if (els.length) addCopies(els, 20 / S.cam.scale, 20 / S.cam.scale)
}

// The clipboard can hold anything, so take only what can be drawn
function readClip(text) {
  const num = v => Number.isFinite(v)
  let els
  try { els = JSON.parse(text) } catch { return [] }
  return (Array.isArray(els) ? els : []).filter(Boolean).slice(0, 5000).filter(({ type, data: d }) => d && (
    type === 'stroke' ? Array.isArray(d.points) && d.points.length && d.points.every(p => Array.isArray(p) && num(p[0]) && num(p[1]))
    : type === 'image' ? [d.x, d.y, d.w, d.h].every(num) && d.w > 0 && d.h > 0 && /^img_[0-9a-f]{32}$/.test(d.image)
    : num(d.x) && num(d.y) && (type === 'text' ? typeof d.content === 'string' : type === 'shape' && SHAPES.includes(d.kind) && num(d.w) && num(d.h))))
}

// Where the mouse is, or the middle of the view
function pasteSpot() {
  const [w, h] = viewSize(), r = overCvs.getBoundingClientRect()
  return worldPt(ptr.at ?? { clientX: r.left + w / 2, clientY: r.top + h / 2 })
}

function pasteEls(els, [tx, ty] = pasteSpot()) {
  if (!els.length) return
  finishEdit()
  const at = [tx, ty].join()
  paste.times = at === paste.at ? paste.times + 1 : 0   // step along rather than stacking up
  paste.at = at
  const b = unionBox(els.map(geomBox)), step = paste.times * 20 / S.cam.scale
  addCopies(els, tx - b.x - b.w / 2 + step, ty - b.y - b.h / 2 + step)
}

function initClipboard() {
  const ready = e => boardHasKeys(e.target) && !ptr.active && canEdit()
  const copy = e => {
    const els = selectedInOrder()
    if (!ready(e) || !els.length || !getSelection().isCollapsed) return false
    e.preventDefault()
    finishEdit()
    e.clipboardData.setData(CLIP_TYPE, JSON.stringify(els.map(({ type, data }) => ({ type, data, board: S.boardId }))))
    e.clipboardData.setData('text/plain', els.filter(el => el.type === 'text').map(el => el.data.content).join('\n'))
    return true
  }
  document.addEventListener('copy', copy)
  document.addEventListener('cut', e => { if (copy(e)) deleteSelected() })
  document.addEventListener('paste', e => {
    if (!ready(e)) return
    e.preventDefault()
    const els = e.clipboardData.getData(CLIP_TYPE)
    if (els) { pasteClip(readClip(els)); return }
    // Word and Excel offer a picture of copied text as well; there, the text is what is wanted
    const files = [...e.clipboardData.files], written = e.clipboardData.getData('text/html') && e.clipboardData.getData('text/plain').trim()
    if (files.length && !written) { addImages(files); return }
    const content = e.clipboardData.getData('text/plain').replace(/\r\n?/g, '\n').replace(/\t/g, '    ').trimEnd().slice(0, 10000)
    if (content.trim()) pasteEls([{ type: 'text', data: { x: 0, y: 0, content, size: S.textSize, color: S.color, font: 'sans-serif', opacity: S.opacity } }])
  })
}

// ─── Pictures ─────────────────────────────────────────────────────────────────
const UPLOAD_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'], UPLOAD_MAX = 20 * 1024 * 1024
let noticeTimer = null

function showNotice(text, error = false, brief = error) {
  clearTimeout(noticeTimer)
  $('notice').textContent = text
  $('notice').hidden = !text
  $('notice').classList.toggle('error', error)
  if (brief) noticeTimer = setTimeout(() => showNotice(''), 8000)
}

// Other formats this browser can open, such as iPhone photos in Safari, and very large files are sent as JPEG
async function uploadable(file) {
  if (UPLOAD_TYPES.includes(file.type) && file.size <= UPLOAD_MAX) return file
  let bmp
  try { bmp = await createImageBitmap(file) } catch { throw new Error('This browser cannot open that kind of image. Try a PNG or JPEG.') }
  const k = Math.min(1, 2560 / Math.max(bmp.width, bmp.height)), cvs = document.createElement('canvas')
  cvs.width = Math.max(1, Math.round(bmp.width * k)); cvs.height = Math.max(1, Math.round(bmp.height * k))
  const ctx = cvs.getContext('2d')
  ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, cvs.width, cvs.height)
  ctx.drawImage(bmp, 0, 0, cvs.width, cvs.height)
  return new Promise((done, fail) => cvs.toBlob(b => b ? done(b) : fail(new Error('The image could not be read.')), 'image/jpeg', 0.9))
}

const uploadImage = async (boardId, file) =>
  apiFetch('POST', `/whiteboards/${boardId}/images`, await uploadable(file), { timeout: 120000 })

const uploadProblem = e => e.status ? e.message : e.name === 'TypeError' || e.name === 'TimeoutError' ? 'The server cannot be reached.' : e.message

// Uploads files and puts them side by side around a point on the board
async function addImages(files, spot = pasteSpot()) {
  const boardId = S.boardId
  const images = files.filter(f => f.type.startsWith('image/') || /\.hei[cf]$/i.test(f.name)).slice(0, 20)
  if (!boardId || !files.length) return
  if (!images.length) { showNotice('Only images can be added to a board.', true); return }
  showNotice(images.length > 1 ? `Adding ${images.length} images…` : 'Adding image…')
  const els = [], [w, h] = viewSize(), scale = S.cam.scale
  let problem = '', x = 0
  for (const file of images) {
    try {
      const { id, width, height } = await uploadImage(boardId, file)
      const k = Math.min(1, w * 0.6 / width, h * 0.6 / height) / scale   // all of it in view
      els.push({ type: 'image', data: { x, y: 0, w: r2(width * k), h: r2(height * k), image: id, opacity: 1 } })
      x += width * k + 20 / scale
    } catch (e) { problem = uploadProblem(e) }
    if (S.boardId !== boardId) { showNotice(''); return }   // moved on to another board
  }
  showNotice(problem && 'Not added: ' + problem, true)
  pasteEls(els, spot)
}

// Pictures belong to a board, so ones copied from another board are added to this one first
async function pasteClip(els) {
  const boardId = S.boardId, spot = pasteSpot(), copies = new Map()
  const foreign = els.filter(el => el.type === 'image' && el.board !== boardId)
  if (!foreign.length) { pasteEls(els); return }
  showNotice('Adding images…')
  let problem = ''
  for (const { board, data: { image } } of foreign) {
    if (copies.has(image)) continue
    copies.set(image, null)
    try {
      if (!/^wb_[0-9a-f]+$/.test(board)) throw new Error('The image could not be read.')
      const res = await fetch(`${API}/whiteboards/${board}/images/${image}`)
      if (!res.ok) throw new Error('You no longer have access to the board it came from.')
      copies.set(image, (await uploadImage(boardId, await res.blob())).id)
    } catch (e) { problem = uploadProblem(e) }
    if (S.boardId !== boardId) { showNotice(''); return }
  }
  showNotice(problem && 'Some images were not added: ' + problem, true)
  pasteEls(els.map(el => foreign.includes(el) ? { ...el, data: { ...el.data, image: copies.get(el.data.image) } } : el)
    .filter(el => el.type !== 'image' || el.data.image), spot)
}

function initImages() {
  const input = $('image-in')
  $('btn-image').addEventListener('click', () => { closePopups(); input.click() })
  input.addEventListener('change', () => { addImages([...input.files]); input.value = '' })

  // Files can be dropped on the board; anywhere else, stop the browser from opening them instead of the app
  const drop = e => {
    if (!e.dataTransfer?.types.includes('Files')) return
    e.preventDefault()
    const onBoard = S.boardId && canEdit() && $('home').hidden && !!e.target.closest?.('#cv')
    e.dataTransfer.dropEffect = onBoard ? 'copy' : 'none'
    cvArea.classList.toggle('dropping', onBoard && e.type === 'dragover')
    if (onBoard && e.type === 'drop') addImages([...e.dataTransfer.files], worldPt(e))
  }
  document.addEventListener('dragover', drop)
  document.addEventListener('drop', drop)
  document.addEventListener('dragleave', e => { if (!e.relatedTarget) cvArea.classList.remove('dropping') })
}

// ─── Comments ─────────────────────────────────────────────────────────────────
// The panel shows all threads, one thread, or the box for starting a new one
const talk = { threads: [], view: null, at: null, editing: null, loads: 0, drafts: new Map() }   // view: null | 'list' | 'new' | a thread's id

const openThread = () => talk.threads.find(t => t.id === talk.view)
const sayError = e => e.status ? e.message : 'The server cannot be reached.'

function clearComments() {
  talk.loads++
  talk.threads = []; talk.drafts.clear()
  showTalk(null)
}

async function loadComments() {
  const boardId = S.boardId, load = ++talk.loads
  if (!boardId) return
  try {
    const threads = await apiFetch('GET', `/whiteboards/${boardId}/comments`)
    if (load !== talk.loads || S.boardId !== boardId) return
    talk.threads = threads
    if (talk.view && !['list', 'new'].includes(talk.view) && !openThread()) showTalk('list')   // it has been deleted
    else renderTalk()
  } catch (e) { console.error('comments not loaded', e) }   // fetched again on the next change or reconnect
}

function newComment(at) {
  talk.at = at
  showNotice('')
  showTalk('new')
}

function showTalk(view, editing = null) {
  // Keep what was being typed for when this view is opened again
  if (talk.view && !talk.editing) talk.drafts.set(talk.view, $('talk-in').value)
  if (view !== 'new') talk.at = null
  talk.view = view; talk.editing = editing
  $('talk-in').value = editing ? editing.body : talk.drafts.get(view) ?? ''
  $('talk-err').textContent = ''
  $('talk').hidden = !view
  $('btn-talk').setAttribute('aria-expanded', !!view)
  if (view) closePopups()
  renderTalk()
  if (editing || view === 'new') $('talk-in').focus()
}

function renderTalk() {
  const { view } = talk, thread = openThread(), open = talk.threads.filter(t => !t.resolved)
  const typing = view === 'new' || !!thread
  $('talk-count').textContent = open.length; $('talk-count').hidden = !open.length
  $('talk-title').textContent = view === 'new' ? 'New comment' : thread ? (thread.resolved ? 'Resolved' : 'Comment') : 'Comments'
  $('talk-all').hidden = !typing
  $('talk-done').hidden = typing
  $('talk-form').hidden = !typing || !canComment()
  $('talk-add').hidden = typing
  $('talk-cancel').hidden = !talk.editing && view !== 'new'
  $('talk-send').textContent = talk.editing ? 'Save' : view === 'new' ? 'Comment' : 'Reply'
  $('talk-in').placeholder = view === 'new' ? 'Write a comment' : 'Write a reply'
  $('talk-in').setAttribute('aria-label', talk.editing ? 'Edit your comment' : $('talk-in').placeholder)
  const mayResolve = thread && canComment() && (canEdit() || thread.comments[0].author_id === S.userId)
  $('talk-resolve').hidden = !mayResolve
  if (thread) $('talk-resolve').textContent = thread.resolved ? 'Reopen' : 'Resolve'

  if (view === 'list') {
    const shown = $('talk-show-done').checked ? talk.threads : open
    $('talk-list').replaceChildren(...shown.toReversed().map(threadItem))
    if (!shown.length) $('talk-list').append(make('p', '', talk.threads.length ? 'Every comment has been resolved.' : 'No comments yet.'))
  } else $('talk-list').replaceChildren(...(thread?.comments.map(commentItem) ?? []))
  renderPins()
}

function whoLine(c, more = '') {
  const line = make('div', 'talk-who'), when = make('span', '', timeAgo(c.created_at) + (c.edited_at ? ' · edited' : '') + more)
  when.title = new Date(c.created_at).toLocaleString()
  line.append(make('b', '', c.author), when)
  return line
}

const bodyOf = c => make('div', c.deleted ? 'talk-body gone' : 'talk-body', c.deleted ? 'This comment was deleted.' : c.body)

function threadItem(t) {
  const first = t.comments.find(c => !c.deleted), n = t.comments.length - 1
  const item = make('button', 'talk-item')
  item.type = 'button'
  item.append(whoLine(first, (n ? ` · ${n} repl${n === 1 ? 'y' : 'ies'}` : '') + (t.resolved ? ' · resolved' : '')), bodyOf(first))
  item.addEventListener('click', () => {
    const [w, h] = viewSize(), [x, y] = cvsPt(t.x, t.y)
    if (x < 20 || x > w - 350 || y < 60 || y > h * 0.4) {   // bring it into the part the panel leaves free
      S.cam.x += w / 2 - x; S.cam.y += h * 0.3 - y
      viewChanged()
    }
    showTalk(t.id)
  })
  return item
}

function commentItem(c) {
  const item = make('div', 'talk-item'), acts = make('div', 'talk-acts'), mine = c.author_id === S.userId
  item.append(whoLine(c), bodyOf(c), acts)
  const act = (text, run) => {
    const b = make('button', 'link-btn', text)
    b.type = 'button'
    b.addEventListener('click', () => run(b))
    acts.append(b)
  }
  if (c.deleted || !canComment()) return item
  if (mine) act('Edit', () => showTalk(talk.view, c))
  if (mine || S.role === 'owner') act('Delete', b => {
    if (!b.classList.contains('sure')) { b.classList.add('sure'); b.textContent = 'Delete for everyone?'; return }
    changeTalk(() => apiFetch('DELETE', `/whiteboards/${S.boardId}/comments/${c.id}`))
  })
  return item
}

// Makes a change, then shows the result; says so if it did not work
async function changeTalk(change) {
  const boardId = S.boardId
  $('talk-err').textContent = ''
  $('talk-send').disabled = $('talk-resolve').disabled = true
  let done = false
  try { await change(); done = true }
  catch (e) { if (S.boardId === boardId) $('talk-err').textContent = 'Not saved: ' + sayError(e) }
  $('talk-send').disabled = $('talk-resolve').disabled = false
  if (done && S.boardId === boardId) await loadComments()
  return done && S.boardId === boardId
}

async function sendComment() {
  const body = $('talk-in').value.trim(), { view, at, editing } = talk
  if (!body || $('talk-send').disabled) return
  const path = `/whiteboards/${S.boardId}/comments`
  let made
  const done = await changeTalk(async () => {
    made = editing ? await apiFetch('PATCH', `${path}/${editing.id}`, { body })
      : view === 'new' ? await apiFetch('POST', path, { body, x: at[0], y: at[1] })
      : await apiFetch('POST', `${path}/${view}/replies`, { body })
  })
  if (!done) return
  if (!editing) talk.drafts.delete(view)
  if (talk.view !== view || talk.editing !== editing) return   // looking at something else by now
  $('talk-in').value = ''
  talk.drafts.delete(view)
  if (view === 'new') { talk.view = null; selectTool('select') }
  showTalk(view === 'new' ? made.id : view)
  $('talk-list').scrollTop = $('talk-list').scrollHeight
}

function renderPins() {
  const pins = []
  const add = (at, text, label, kind, onClick) => {
    const pin = make('button', 'pin ' + kind, text)
    pin.type = 'button'; pin.title = label; pin.setAttribute('aria-label', label)
    pin._at = at
    if (onClick) pin.addEventListener('click', onClick)
    placeCursor(pin)
    pins.push(pin)
  }
  for (const t of talk.threads) {
    if (t.resolved && t.id !== talk.view && !(talk.view === 'list' && $('talk-show-done').checked)) continue
    const first = t.comments.find(c => !c.deleted)
    add([t.x, t.y], first.author[0].toUpperCase(), `${first.author}: ${first.body.slice(0, 80)}`,
      (t.id === talk.view ? 'open' : '') + (t.resolved ? ' done' : ''), () => showTalk(t.id === talk.view ? null : t.id))
  }
  if (talk.at) add(talk.at, '+', 'New comment', 'open')
  $('pins').replaceChildren(...pins)
}

function initComments() {
  $('btn-talk').addEventListener('click', () => showTalk(talk.view ? null : 'list'))
  $('talk-all').addEventListener('click', () => showTalk('list'))
  $('talk-close').addEventListener('click', () => showTalk(null))
  $('talk-show-done').addEventListener('change', renderTalk)
  $('talk-add').addEventListener('click', () => {
    showTalk(null); selectTool('comment')
    showNotice('Click the spot you want to comment on.', false, true)
  })
  $('talk-cancel').addEventListener('click', () => {
    const { view, editing } = talk
    if (!editing) $('talk-in').value = ''
    showTalk(editing ? view : null)
  })
  $('talk-resolve').addEventListener('click', () => {
    const t = openThread()
    changeTalk(() => apiFetch('PUT', `/whiteboards/${S.boardId}/comments/${t.id}/resolved`, { resolved: !t.resolved }))
      .then(done => { if (done && !t.resolved && talk.view === t.id) showTalk('list') })
  })
  $('talk-form').addEventListener('submit', e => { e.preventDefault(); sendComment() })
  $('talk').addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.stopPropagation(); showTalk(null) }
    if (e.target === $('talk-in') && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendComment() }
  })
  $('pins').addEventListener('wheel', onWheel, { passive: false })   // pins should not block scrolling
}

// ─── Arranging ────────────────────────────────────────────────────────────────
function arrange(front) {
  finishEdit()
  const els = selectedInOrder()
  const others = liveEls().filter(el => !S.selected.has(el.element_id)).map(el => el.z_index)
  if (!els.length || !others.length) return
  const base = front ? others.reduce((a, b) => Math.max(a, b)) + 1 : others.reduce((a, b) => Math.min(a, b)) - els.length
  record(els.map((el, i) => ({ element_id: el.element_id, before: elState(el), after: { ...elState(el), z_index: base + i } }))
    .filter(c => c.before.z_index !== c.after.z_index))
}

function nudge(dx, dy) {
  if (pending?.key !== 'nudge') {
    finishEdit()
    const p = pending = { key: 'nudge', ids: selectedLive(), dx: 0, dy: 0, commit() {
      if (!p.dx && !p.dy) return
      pushAction({ type: 'move', element_ids: p.ids, dx: p.dx, dy: p.dy })
      postEvent({ type: 'element.move', payload: { element_ids: p.ids, dx: p.dx, dy: p.dy } })
    } }
  }
  pending.dx += dx; pending.dy += dy
  applyMoveLocally(pending.ids, dx, dy)
  clearTimeout(pending.timer)
  pending.timer = setTimeout(finishEdit, 400)   // a run of presses is one change
  renderAll(); drawSelectionOverlay()
}

// ─── Remote cursors ───────────────────────────────────────────────────────────
function getCursorColor(cid) {
  if (!S.cursorColors.has(cid))
    S.cursorColors.set(cid, CURSOR_COLORS[S.cursorColors.size % CURSOR_COLORS.length])
  return S.cursorColors.get(cid)
}

function showRemoteCursor(cid, label, wx, wy) {
  const layer = $('cursors')
  let el = layer.querySelector(`[data-cid="${CSS.escape(cid)}"]`)
  if (!el) {
    el = document.createElement('div')
    el.className = 'rcursor'
    el.dataset.cid = cid
    const dot = document.createElement('div')
    dot.className = 'rcursor-dot'
    dot.style.background = getCursorColor(cid)
    const name = document.createElement('div')
    name.className = 'rcursor-name'
    name.style.background = getCursorColor(cid)
    name.textContent = label.length > 14 ? label.slice(0, 14) + '…' : label
    el.appendChild(dot); el.appendChild(name)
    layer.appendChild(el)
  }
  el._at = [wx, wy]
  placeCursor(el)
  clearTimeout(el._t)
  el._t = setTimeout(() => el.remove(), 6000)
}

function placeCursor(el) {
  const [cx, cy] = cvsPt(...el._at)
  el.style.left = cx + 'px'; el.style.top = cy + 'px'
}

// ─── Undo / Redo ──────────────────────────────────────────────────────────────
async function undo() {
  finishEdit()
  if (!S.undoStack.length || !S.boardId) return
  const action = S.undoStack.pop()
  S.redoStack.push(action)

  if (action.type === 'create') {
    const el = S.elements.get(action.snapshot.element_id)
    if (el) el.deleted = true
    renderAll(); drawSelectionOverlay()
    await postEvent({ type: 'element.delete', payload: { element_id: action.snapshot.element_id } })

  } else if (action.type === 'delete') {
    for (const snap of action.snapshots) {
      const el = S.elements.get(snap.element_id)
      if (el) { el.deleted = false; el.data = JSON.parse(JSON.stringify(snap.data)); el.z_index = snap.z_index }
      else S.elements.set(snap.element_id, { ...snap, deleted: false, data: JSON.parse(JSON.stringify(snap.data)) })
    }
    renderAll()
    await postEvents(action.snapshots.map(s => ({
      type: 'element.create',
      payload: { element_id: s.element_id, type: s.type, z_index: s.z_index, data: s.data },
    })))

  } else if (action.type === 'move') {
    applyMoveLocally(action.element_ids, -action.dx, -action.dy)
    renderAll(); drawSelectionOverlay()
    await postEvent({ type: 'element.move', payload: { element_ids: action.element_ids, dx: -action.dx, dy: -action.dy } })

  } else if (action.type === 'change') {
    await commitChanges(action.changes, 'after', 'before')
  }
}

async function redo() {
  finishEdit()
  if (!S.redoStack.length || !S.boardId) return
  const action = S.redoStack.pop()
  S.undoStack.push(action)

  if (action.type === 'create') {
    const el = S.elements.get(action.snapshot.element_id)
    if (el) { el.deleted = false; el.data = JSON.parse(JSON.stringify(action.snapshot.data)) }
    renderAll()
    await postEvent({ type: 'element.create', payload: { element_id: action.snapshot.element_id, type: action.snapshot.type, z_index: action.snapshot.z_index, data: action.snapshot.data } })

  } else if (action.type === 'delete') {
    for (const snap of action.snapshots) {
      const el = S.elements.get(snap.element_id)
      if (el) el.deleted = true
    }
    renderAll(); drawSelectionOverlay()
    await postEvents(action.snapshots.map(s => ({
      type: 'element.delete',
      payload: { element_id: s.element_id },
    })))

  } else if (action.type === 'move') {
    applyMoveLocally(action.element_ids, action.dx, action.dy)
    renderAll(); drawSelectionOverlay()
    await postEvent({ type: 'element.move', payload: { element_ids: action.element_ids, dx: action.dx, dy: action.dy } })

  } else if (action.type === 'change') {
    await commitChanges(action.changes, 'before', 'after')
  }
}

// ─── Changes to existing elements ─────────────────────────────────────────────
// A 'change' action holds [{ element_id, before, after }]; null means "not on the board".
const elState = el => ({ type: el.type, z_index: el.z_index, data: structuredClone(el.data) })
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)

// What to send so that one state becomes the other, leaving alone whatever others may have changed.
// Updates cannot remove a field, so one that goes away is set to what it means when missing.
const WHEN_MISSING = { opacity: 1, fill: 'transparent', size: 18, width: 2, color: '#1e1e1e' }
function patchFor(from, to) {
  const data = {}
  for (const k of Object.keys({ ...from.data, ...to.data }))
    if (!same(from.data[k], to.data[k])) data[k] = structuredClone(to.data[k] ?? WHEN_MISSING[k] ?? null)
  return { ...(from.z_index !== to.z_index && { z_index: to.z_index }), data }
}

function changedSince(orig) {
  return [...orig].filter(([eid]) => S.elements.has(eid) && !S.elements.get(eid).deleted)
    .map(([element_id, before]) => ({ element_id, before, after: elState(S.elements.get(element_id)) }))
    .filter(c => !same(c.before, c.after))
}

function record(changes) {
  if (!changes.length) return
  pushAction({ type: 'change', changes })
  commitChanges(changes, 'before', 'after')
}

function applyChanges(changes, side) {
  const other = side === 'after' ? 'before' : 'after'
  for (const c of changes) {
    const el = S.elements.get(c.element_id), to = c[side], from = c[other]
    const now = new Date().toISOString()
    if (!to) { if (el) el.deleted = true; S.selected.delete(c.element_id); continue }
    if (el && from) {
      const patch = patchFor(from, to)
      Object.assign(el, patch, { data: { ...el.data, ...patch.data }, updated_at: now })
      continue
    }
    S.elements.set(c.element_id, {
      created_at: now, created_by: S.userId, seq: null, ...el, updated_at: now,
      element_id: c.element_id, deleted: false, ...structuredClone(to),
    })
  }
  renderAll(); drawSelectionOverlay()
}

async function commitChanges(changes, from, to) {
  applyChanges(changes, to)
  await postEvents(changes.map(c => {
    const { element_id } = c
    if (!c[to])   return { type: 'element.delete', payload: { element_id } }
    if (!c[from]) return { type: 'element.create', payload: { element_id, ...c[to] } }
    return { type: 'element.update', payload: { element_id, ...patchFor(c[from], c[to]) } }
  }))
}

// A slider drag or a run of arrow keys shows at once but is saved as one change when it ends
let pending = null   // { key, commit, timer }

function finishEdit() {
  const p = pending
  pending = null
  if (p) { clearTimeout(p.timer); p.commit() }
}

// ─── Chat ─────────────────────────────────────────────────────────────────────
// Conversations are kept per board in this browser: [{ role, text, ids?, failed? }]
const CHAT_ON = document.body.dataset.chat === 'on'   // set by the server: AI_ENABLED, or Site admin, AI
const CHAT_IDEAS = ['Draw a red house with a blue door', 'Sketch a simple login flowchart', 'What is on this board?']
const CHAT_KEEP = 100, CHAT_HISTORY = 20
const smallScreen = matchMedia('(max-width: 768px)')
const chat = { log: [], busyBoard: null }

const chatKey = boardId => 'wb_chat_' + boardId

function readChat(boardId) {
  try {
    const log = JSON.parse(localStorage.getItem(chatKey(boardId)))
    return Array.isArray(log) ? log : []
  } catch { return [] }
}

function addMessage(boardId, msg) {
  const log = [...(boardId === S.boardId ? chat.log : readChat(boardId)), msg].slice(-CHAT_KEEP)
  saveChat(boardId, log)
}

function saveChat(boardId, log) {
  try { localStorage.setItem(chatKey(boardId), JSON.stringify(log)) } catch (e) { console.warn('chat not saved', e) }
  if (boardId === S.boardId) { chat.log = log; renderChat() }
}

function make(tag, className, text) {
  const el = document.createElement(tag)
  if (className) el.className = className
  if (text) el.textContent = text
  return el
}

function makeBtn(text, onClick) {
  const b = make('button', 'btn btn-sm', text)
  b.type = 'button'; b.disabled = !!chat.busyBoard
  b.addEventListener('click', onClick)
  return b
}

function renderChat() {
  if (!CHAT_ON) return
  const box = $('chat-log'), pending = chat.busyBoard === S.boardId && !!S.boardId
  box.replaceChildren()

  if (!chat.log.length && !pending) {
    const empty = make('div', 'chat-empty', 'Tell me what to draw, then keep chatting to refine it.')
    for (const idea of CHAT_IDEAS) empty.append(makeBtn(idea, () => sendMessage(idea)))
    box.append(empty)
  }
  chat.log.forEach((m, i) => {
    const el = make('div', 'msg ' + (m.failed ? 'error' : m.role), m.text)
    if (m.ids?.length) el.append(make('span', 'msg-meta', `${m.ids.length} element${m.ids.length > 1 ? 's' : ''} changed`))
    if (m.failed && !m.limit && i === chat.log.length - 1) el.append(makeBtn('Try again', retryMessage))
    if (m.limit && i === chat.log.length - 1 && S.billing?.plan !== 'team') el.append(makeBtn('See plans', showAccount))
    box.append(el)
  })
  if (pending) {
    const el = make('div', 'msg assistant pending')
    el.setAttribute('aria-label', 'Drawing')
    el.append(make('i'), make('i'), make('i'))
    box.append(el)
  }
  $('chat-send').disabled  = !!chat.busyBoard
  $('chat-clear').disabled = !!chat.busyBoard || !chat.log.length
  box.scrollTop = box.scrollHeight
}

function retryMessage() {
  // Drop the error and the message that caused it, then send that message again
  const prompt = chat.log.at(-2)?.text
  if (!prompt || chat.busyBoard) return
  chat.log = chat.log.slice(0, -2)
  sendMessage(prompt)
}

// Recent turns for the model, leaving out failed exchanges
function chatHistory() {
  return chat.log
    .filter((m, i) => !m.failed && !chat.log[i + 1]?.failed)
    .slice(-CHAT_HISTORY)
    .map(m => ({ role: m.role, text: m.text, element_ids: m.ids || [] }))
}

async function sendMessage(prompt) {
  if (!prompt || chat.busyBoard) return
  if (!S.boardId) { openHome(); return }

  const boardId = S.boardId
  const history = chatHistory()
  const { x, y, scale } = S.cam
  chat.busyBoard = boardId
  addMessage(boardId, { role: 'user', text: prompt })

  let reply
  try {
    const res = await apiFetch('POST', `/whiteboards/${boardId}/draw`, {
      prompt, history,
      viewport: { x: -x / scale, y: -y / scale, w: cvArea.offsetWidth / scale, h: cvArea.offsetHeight / scale },
    })
    if (S.boardId === boardId && res.changes.length) {
      applyChanges(res.changes, 'after')
      pushAction({ type: 'change', changes: res.changes })
    }
    reply = { role: 'assistant', text: res.message || 'Done.', ids: res.changes.map(c => c.element_id) }
    if (res.usage) setUsage(res.usage)
  } catch (e) {
    reply = { role: 'assistant', text: e.message, failed: true, limit: e.code === 'AI_LIMIT' }
    if (e.code === 'AI_LIMIT' && e.details?.usage) setUsage(e.details.usage)
  }
  chat.busyBoard = null
  addMessage(boardId, reply)
  if (S.boardId !== boardId) renderChat()   // re-enable sending on the board now open
}

function sizeChatInput() {
  const t = $('chat-in')
  t.style.height = 'auto'
  t.style.height = t.scrollHeight + 2 + 'px'
}

function submitChat() {
  const input = $('chat-in'), prompt = input.value.trim()
  if (!prompt || chat.busyBoard) return
  if (S.boardId) { input.value = ''; sizeChatInput() }
  sendMessage(prompt)
}

function toggleChat(open) {
  $('chat').hidden = !open
  $('btn-chat').setAttribute('aria-expanded', open)
  if (!smallScreen.matches) localStorage.setItem('wb_chat_open', open ? '1' : '0')
  if (open) { sizeChatInput(); $('chat-log').scrollTop = $('chat-log').scrollHeight; placeChat() }
}

function floatChat(floating) {
  $('chat').classList.toggle('floating', floating)
  const label = floating ? 'Dock chat to the right' : 'Undock chat'
  $('chat-dock').title = label
  $('chat-dock').setAttribute('aria-label', label)
  localStorage.setItem('wb_chat_float', floating ? '1' : '0')
  placeChat()
  $('chat-log').scrollTop = $('chat-log').scrollHeight
}

// Move the floating panel, or with no arguments pull it back inside the window
function placeChat(x, y) {
  const el = $('chat')
  if (el.hidden || smallScreen.matches || !el.classList.contains('floating')) return
  const r = el.getBoundingClientRect()
  x = Math.max(0, Math.min(x ?? r.left, innerWidth - r.width))
  y = Math.max(46, Math.min(y ?? r.top, innerHeight - r.height))
  el.style.setProperty('--chat-x', x + 'px')
  el.style.setProperty('--chat-y', y + 'px')
  el.style.setProperty('--chat-r', 'auto')
}

function setChatWidth(w) {
  w = Math.round(Math.max(280, Math.min(w, 640, innerWidth * 0.4)))
  $('chat').style.setProperty('--chat-w', w + 'px')
  localStorage.setItem('wb_chat_w', w)
}

// Calls onMove(event, start) while the pointer is held down on el
function onDrag(el, begin, onMove) {
  el.addEventListener('pointerdown', e => {
    const start = e.button === 0 && begin(e)
    if (!start) return
    e.preventDefault()
    el.setPointerCapture(e.pointerId)
    const move = ev => onMove(ev, start)
    const end = () => {
      el.removeEventListener('pointermove', move)
      el.removeEventListener('pointerup', end)
      el.removeEventListener('pointercancel', end)
    }
    el.addEventListener('pointermove', move)
    el.addEventListener('pointerup', end)
    el.addEventListener('pointercancel', end)
  })
}

function initChat() {
  if (!CHAT_ON) return
  $('btn-chat').hidden = false
  const panel = $('chat'), input = $('chat-in')
  const savedW = +localStorage.getItem('wb_chat_w')
  if (savedW) panel.style.setProperty('--chat-w', savedW + 'px')
  floatChat(localStorage.getItem('wb_chat_float') === '1')
  const restore = () => toggleChat(!smallScreen.matches && localStorage.getItem('wb_chat_open') !== '0')
  restore()
  smallScreen.addEventListener('change', restore)
  addEventListener('resize', () => placeChat())

  $('btn-chat').addEventListener('click', () => {
    toggleChat(panel.hidden)
    if (!panel.hidden) input.focus()
  })
  $('chat-close').addEventListener('click', () => { toggleChat(false); $('btn-chat').focus() })
  $('chat-dock').addEventListener('click', () => floatChat(!panel.classList.contains('floating')))
  $('chat-clear').addEventListener('click', () => { if (S.boardId && !chat.busyBoard) saveChat(S.boardId, []) })
  $('chat-form').addEventListener('submit', e => { e.preventDefault(); submitChat() })
  input.addEventListener('input', sizeChatInput)
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submitChat() }
  })

  onDrag($('chat-resize'), () => true, e => setChatWidth(innerWidth - e.clientX))
  $('chat-resize').addEventListener('keydown', e => {
    const step = { ArrowLeft: 20, ArrowRight: -20 }[e.key]
    if (step) { e.preventDefault(); setChatWidth(panel.offsetWidth + step) }
  })
  onDrag($('chat-hdr'), e => {
    if (smallScreen.matches || !panel.classList.contains('floating') || e.target.closest('button')) return null
    const r = panel.getBoundingClientRect()
    return { dx: e.clientX - r.left, dy: e.clientY - r.top }
  }, (e, start) => placeChat(e.clientX - start.dx, e.clientY - start.dy))

  renderChat()
}

// ─── Board management ─────────────────────────────────────────────────────────
function hashRef() {
  try { return decodeURIComponent(location.hash.slice(1)) } catch { return '' }
}

let loads = 0   // only the newest request to open a board counts

// quiet: reload the board in place, leaving the home screen open if it is
async function loadBoard(ref, quiet = false) {
  const load = ++loads
  finishEdit()
  $('home-err').textContent = ''
  try {
    // Fetch everything first, so the current board stays usable until the new one is ready
    const wb = await apiFetch('GET', `/whiteboards/${encodeURIComponent(ref)}`)
    await settleSaves(wb.id)
    const snap = await apiFetch('GET', `/whiteboards/${wb.id}/snapshot`)
    if (load !== loads) return

    finishEdit()
    $('text-in').blur()   // saves unfinished text to the board it was typed on
    cancelGesture()
    const switched = S.boardId !== wb.id
    S.boardId = wb.id; S.slug = wb.slug; S.owned = wb.role === 'owner'
    S.role = wb.role; S.agent = wb.can_use_agent
    if (switched) { pictures.clear(); showNotice(''); clearComments() }
    S.elements.clear(); S.undoStack = []; S.redoStack = []; S.selected.clear(); clearOver()
    $('cursors').replaceChildren()
    for (const el of snap.elements) S.elements.set(el.element_id, el)
    S.lastSeq = snap.seq
    if (switched) showDrawing()

    viewChanged()
    chat.log = readChat(wb.id); renderChat()
    const url = '#' + encodeURIComponent(wb.slug)
    if (location.hash !== url) history[hashRef() === ref ? 'replaceState' : 'pushState'](null, '', url)
    setBoardTitle(wb.title)
    S.visibility = wb.visibility
    S.linkRole = wb.link_role
    $('btn-share').hidden = !S.owned
    showAccess()
    connectWS(wb.id)
    if (!quiet) closeHome()
  } catch (e) {
    if (load !== loads) return
    if (S.boardId) history.replaceState(null, '', '#' + encodeURIComponent(S.slug))   // still on the old board
    openHome('Could not open: ' + e.message)
  }
}

// Start at the top left as usual, unless the drawing is somewhere else
function showDrawing() {
  S.cam = { x: 0, y: 0, scale: 1 }
  const boxes = liveEls().map(elBounds).filter(Boolean)
  if (boxes.length && !boxes.some(b => inView(b))) fitAll(1)
}

function leaveBoard(reason) {
  S.ws = null
  clearTimeout(pending?.timer); pending = null
  S.boardId = S.boardTitle = S.slug = S.role = null; S.owned = S.agent = false
  showAccess()
  S.elements.clear(); S.undoStack = []; S.redoStack = []; S.selected.clear()
  $('cursors').replaceChildren(); clearComments()
  renderAll(); clearOver()
  history.replaceState(null, '', location.pathname)
  setBoardTitle('')
  $('btn-share').hidden = true
  openHome(reason)
}

// ─── Board names ──────────────────────────────────────────────────────────────
function setBoardTitle(title) {
  S.boardTitle = title
  const btn = $('board-title')
  btn.textContent = title
  btn.disabled = !S.owned
  btn.title = S.owned ? 'Rename this board' : ''
  document.title = title ? title + ' – Whiteboard AI' : 'Whiteboard AI'
  $('home-back').textContent = '← Back to ' + title
}

// Replaces a name with a text box until Enter, Esc or a click elsewhere
function editTitle(label, title, save) {
  const input = make('input', 'modal-in title-edit')
  const returnFocus = document.activeElement !== document.body   // not after a mouse click: Space should move the board
  input.value = title; input.maxLength = 200
  input.setAttribute('aria-label', 'Board name')
  let done = false
  const finish = (keep, refocus) => {
    if (done) return
    done = true
    const next = input.value.trim()
    input.replaceWith(label)
    if (refocus && returnFocus) label.focus()
    if (keep && next && next !== title) save(next)
  }
  input.addEventListener('keydown', e => {
    e.stopPropagation()
    if (e.isComposing) return
    if (e.key === 'Enter') finish(true, true)
    if (e.key === 'Escape') finish(false, true)
  })
  input.addEventListener('blur', () => finish(true, false))
  label.replaceWith(input)
  input.focus(); input.select()
}

// ─── Site admin: every account and board ──────────────────────────────────────
const admin = { view: 'users', page: 1, loads: 0, timer: null }

function openAdmin() {
  finishEdit(); closePopups()
  $('admin-err').textContent = ''
  if (!$('admin').hidden) return
  $('admin').hidden = false
  document.body.classList.add('at-home')
  for (const id of ['cv', 'chat', 'home']) $(id).inert = true
  $('admin-search').value = ''
  showAdminView(admin.view)
}

function closeAdmin() {
  admin.loads++
  $('admin').hidden = true
  $('home').inert = false
  if ($('home').hidden) {
    document.body.classList.remove('at-home')
    for (const id of ['cv', 'chat']) $(id).inert = false
  }
  if (!S.boardId && $('home').hidden) openHome()
}

function showAdminView(view) {
  admin.view = view
  for (const t of document.querySelectorAll('.admin-tab')) t.setAttribute('aria-pressed', t.dataset.view === view)
  $('admin-bar').hidden = view === 'log'
  $('admin-deleted-lbl').hidden = view !== 'boards'
  $('admin-search').placeholder = view === 'users' ? 'Search by username or email' : 'Search by name or owner'
  $('admin-list').replaceChildren()
  const ai = view === 'ai'
  $('admin-ai').hidden = !ai; $('admin-list').hidden = ai; $('admin-more').hidden = true
  if (ai) { $('admin-bar').hidden = true; loadAISettings(); return }
  loadAdmin()
}

// --- Site admin: AI settings ---
// Keys come back as their last 4 characters only. An empty key field leaves the key as it is.
async function loadAISettings() {
  const load = ++admin.loads
  $('admin-note').textContent = 'Loading…'; $('admin-err').textContent = ''; showAIMsg('')
  try {
    const a = await apiFetch('GET', '/admin/ai')
    if (load === admin.loads) fillAISettings(a)
  } catch (e) { $('admin-err').textContent = adminFail(e) }
  $('admin-note').textContent = ''
}

function fillAISettings(a) {
  $('ai-enabled').checked = a.enabled
  $('ai-state').textContent = a.ready ? 'People allowed to use the AI chat can use it now.'
    : a.enabled ? `The chat is on, but there is no key for ${a.model}, so chats fail until one is added.` : 'The chat is off for everyone.'
  $('ai-model').value = a.model
  for (const k of ['openai', 'anthropic']) {
    const tail = a[k + '_key'], from = a[k + '_key_from'], input = $('ai-' + k)
    input.value = ''
    input.placeholder = tail ? `Set ${from === 'env' ? 'in .env' : 'here'}: ${tail}. Type a new key to replace it.` : 'Not set'
    $(`ai-${k}-clear`).hidden = from !== 'site'
  }
  $('ai-budget').value = a.budget; $('ai-price-in').value = a.price_in; $('ai-price-out').value = a.price_out
  $('ai-spend').textContent = `Spent this month: $${a.spend.toFixed(2)}` + (a.budget ? ` of $${a.budget}.` : ', with no limit.')
}

function showAIMsg(text, good = true) {
  $('ai-msg').className = good ? 'form-ok' : 'form-err'
  $('ai-msg').textContent = text
}

async function saveAISettings(change) {
  const form = $('admin-ai')
  for (const el of form.elements) el.disabled = true
  showAIMsg(change.openai_key || change.anthropic_key ? 'Checking the key…' : 'Saving…')
  try {
    const a = await apiFetch('PUT', '/admin/ai', change)
    fillAISettings(a)
    showAIMsg(a.enabled !== CHAT_ON ? 'Saved. Reload the page to see the change to the chat.' : 'Saved.')
  } catch (e) { showAIMsg(adminFail(e), false) }
  for (const el of form.elements) el.disabled = false
}

const adminFail = e => e.status ? e.message : 'The server cannot be reached.'

async function loadAdmin(page = 1) {
  const load = ++admin.loads, view = admin.view
  clearTimeout(admin.timer)
  const note = $('admin-note'), more = $('admin-more')
  if (page === 1) more.hidden = true
  more.disabled = true
  if (!$('admin-list').children.length) note.textContent = 'Loading…'
  try {
    const query = new URLSearchParams({ page, per_page: 50 })
    if (view !== 'log') query.set('q', $('admin-search').value.trim())
    if (view === 'boards') query.set('status', $('admin-deleted').checked ? 'deleted' : 'active')
    const res = await apiFetch('GET', `/admin/${view}?${query}`)
    if (load !== admin.loads) return
    admin.page = page
    const rows = res.data.map({ users: userRow, boards: adminBoardRow, log: logRow }[view])
    if (page === 1) $('admin-list').replaceChildren(...rows)
    else $('admin-list').append(...rows)
    more.hidden = page >= res.pagination.total_pages
    note.textContent = res.pagination.total ? ''
      : view === 'log' ? 'No admin actions yet.' : query.get('q') ? `Nothing matches “${query.get('q')}”.`
      : view === 'boards' && $('admin-deleted').checked ? 'No deleted boards.' : 'Nothing here yet.'
  } catch (e) {
    if (load !== admin.loads) return
    note.textContent = 'Could not load: ' + adminFail(e) + ' '
    if (e.status !== 403) note.append(makeBtn('Try again', () => loadAdmin(page)))
  } finally {
    if (load === admin.loads) more.disabled = false
  }
}

// A button that asks once more before doing something with lasting effects
function adminBtn(text, run, { confirm, danger } = {}) {
  const b = make('button', 'btn' + (danger ? ' danger' : ''), text)
  b.type = 'button'
  b.addEventListener('click', async () => {
    if (confirm && !b.classList.contains('sure')) {
      b.classList.add('sure'); b.textContent = confirm
      setTimeout(() => { b.classList.remove('sure'); b.textContent = text }, 5000)
      return
    }
    await adminRun(b, run)
  })
  return b
}

async function adminRun(button, run) {
  $('admin-err').textContent = ''
  const row = button.closest('li')
  for (const b of row.querySelectorAll('button, input')) b.disabled = true
  try { await run() }
  catch (e) { $('admin-err').textContent = adminFail(e) }
  for (const b of row.querySelectorAll('button, input')) b.disabled = false
}

function adminRow(main, acts) {
  const li = make('li', 'adm-row'), box = make('div', 'adm-acts')
  box.append(...acts)
  li.append(main, box)
  return li
}

function badge(text, kind = '') { return make('span', 'badge ' + kind, text) }

function userRow(u) {
  const me = u.id === S.userId, main = make('div', 'adm-main'), name = make('div', 'adm-name', u.username)
  if (me) name.append(badge('You', 'me'))
  if (u.is_admin) name.append(badge('Admin'))
  if (u.disabled) name.append(badge('Turned off', 'off'))
  if (u.can_use_ai && !u.is_admin) name.append(badge('AI chat'))
  if (u.plan !== 'free') name.append(badge(PLAN_NAMES[u.plan] + (u.plan_until ? ' until ' + new Date(u.plan_until).toLocaleDateString() : '')))
  const signIn = [...u.emails, ...(u.has_password ? ['password'] : [])].join(' · ') || 'no way to sign in'
  main.append(name, make('div', 'adm-meta', `${signIn} · joined ${new Date(u.created_at).toLocaleDateString()} · ${u.boards} board${u.boards === 1 ? '' : 's'}`
    + (u.ai_chats ? ` · ${u.ai_chats} AI chat${u.ai_chats === 1 ? '' : 's'} this month` : '')))

  const replace = async change => {
    const fresh = await apiFetch('PATCH', `/admin/users/${u.id}`, change)
    row.replaceWith(userRow(fresh))
  }
  const acts = []
  if (!(me && u.is_admin)) acts.push(u.is_admin ? adminBtn('Remove admin', () => replace({ is_admin: false }))
    : adminBtn('Make admin', () => replace({ is_admin: true }), { confirm: 'Make admin?' }))
  if (!u.is_admin) acts.push(u.can_use_ai ? adminBtn('Remove AI chat', () => replace({ can_use_ai: false }))
    : adminBtn('Allow AI chat', () => replace({ can_use_ai: true })))
  if (!u.is_admin) acts.push(adminBtn('Plan…', () => askPlan()))   // admins have no AI limit
  if (!me) {
    acts.push(u.disabled ? adminBtn('Turn on', () => replace({ disabled: false }))
      : adminBtn('Turn off', () => replace({ disabled: true }), { confirm: 'Turn off?', danger: true }))
    acts.push(adminBtn('Sign out everywhere', () => apiFetch('POST', `/admin/users/${u.id}/sign-out`), { confirm: 'Sign out?' }))
    acts.push(adminBtn('Delete…', () => askDelete(), { danger: true }))
  }
  const row = adminRow(main, acts)

  function askPlan() {
    if (row.querySelector('.adm-ask')) return
    const ask = make('div', 'adm-ask'), pick = make('select', 'modal-in'), until = make('input', 'modal-in')
    pick.setAttribute('aria-label', 'Plan')
    for (const [k, v] of Object.entries(PLAN_NAMES)) pick.append(Object.assign(make('option', '', v), { value: k, selected: k === u.plan }))
    Object.assign(until, { type: 'date', value: u.plan_until?.slice(0, 10) || '' })
    until.setAttribute('aria-label', 'Until (empty for no end)')
    const sync = () => { until.disabled = pick.value === 'free' }
    pick.addEventListener('change', sync); sync()
    ask.append(make('p', '', `Plan for ${u.username}. Leave the date empty for no end.`), pick, until,
      adminBtn('Save plan', () => replace({ plan: pick.value, plan_until: pick.value === 'free' ? null : until.value || null })),
      adminBtn('Cancel', () => ask.remove()))
    row.append(ask)
    pick.focus()
  }

  function askDelete() {
    if (row.querySelector('.adm-ask')) return
    const ask = make('div', 'adm-ask')
    const go = boards => adminBtn(boards === 'transfer' ? 'Delete, give boards to me' : 'Delete with their boards', async () => {
      await apiFetch('DELETE', `/admin/users/${u.id}?boards=${boards}`)
      row.remove()
    }, { danger: true })
    ask.append(make('p', '', `Delete the account ${u.username}? It cannot be undone. Deleted boards can still be restored by an admin.`),
      go('transfer'), go('delete'), adminBtn('Cancel', () => ask.remove()))
    row.append(ask)
    ask.querySelector('button').focus()
  }
  return row
}

function adminBoardRow(b) {
  const deleted = !!b.deleted_at, main = make('div', 'adm-main')
  const name = make(deleted ? 'div' : 'a', 'adm-name', b.title)
  if (!deleted) {
    name.href = '#' + encodeURIComponent(b.slug)
    name.addEventListener('click', e => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); openFromAdmin(b) })
  }
  const parts = [`Owner: ${b.owner_name || 'nobody'}`, ACCESS_LABELS[b.visibility]]
  if (b.people) parts.push(`${b.people} ${b.people === 1 ? 'person' : 'people'} added`)
  if (b.image_bytes) parts.push(`${(b.image_bytes / 1048576).toFixed(1)} MB of images`)
  parts.push(deleted ? 'deleted ' + timeAgo(b.deleted_at).toLowerCase() : 'changed ' + timeAgo(b.updated_at).toLowerCase())
  main.append(name, make('div', 'adm-meta', parts.join(' · ')))

  const acts = deleted
    ? [adminBtn('Restore', async () => { await apiFetch('POST', `/admin/boards/${b.id}/restore`); row.remove() })]
    : [adminBtn('Open', () => openFromAdmin(b)), adminBtn('Change owner…', () => askOwner()),
       adminBtn('Delete', async () => { await apiFetch('DELETE', `/admin/boards/${b.id}`); row.remove() }, { confirm: 'Delete?', danger: true })]
  const row = adminRow(main, acts)

  function askOwner() {
    if (row.querySelector('.adm-ask')) return
    const ask = make('form', 'adm-ask'), input = make('input', 'modal-in')
    input.placeholder = 'Username or email of the new owner'; input.setAttribute('aria-label', 'New owner')
    input.autocomplete = 'off'; input.autocapitalize = 'none'; input.spellcheck = false; input.required = true
    const save = make('button', 'btn btn-primary', 'Give it to them')
    ask.append(input, save, adminBtn('Cancel', () => ask.remove()))
    ask.addEventListener('submit', e => {
      e.preventDefault()
      adminRun(save, async () => row.replaceWith(adminBoardRow(await apiFetch('PATCH', `/admin/boards/${b.id}`, { owner: input.value.trim() }))))
    })
    ask.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); ask.remove() } })
    row.append(ask)
    input.focus()
  }
  return row
}

function openFromAdmin(b) {
  closeAdmin(); closeHome()
  if (b.id !== S.boardId) loadBoard(b.id)
}

const ADMIN_ACTIONS = {
  'user.admin': t => `made ${t} a site admin`, 'user.unadmin': t => `removed ${t}'s admin rights`,
  'user.disable': t => `turned off ${t}`, 'user.enable': t => `turned on ${t}`,
  'user.ai_on': t => `let ${t} use the AI chat`, 'user.ai_off': t => `stopped ${t} using the AI chat`,
  'user.sign_out': t => `signed out ${t} everywhere`, 'user.delete': t => `deleted the account ${t}`,
  'board.open': t => `opened “${t}”`, 'board.owner': t => `changed the owner of “${t}”`,
  'board.delete': t => `deleted “${t}”`, 'board.restore': t => `restored “${t}”`,
  'user.plan': t => `changed ${t}'s plan`, 'settings.ai': () => 'changed the AI settings',
}

function logRow(e) {
  const li = make('li', 'adm-log'), when = make('time', '', timeAgo(e.ts))
  when.dateTime = e.ts; when.title = new Date(e.ts).toLocaleString()
  const what = (ADMIN_ACTIONS[e.action] ?? (t => `${e.action} ${t}`))(e.target_name)
  li.append(when, make('b', '', e.actor_name), ' ' + what + (e.detail ? ` (${e.detail})` : ''))
  return li
}

function initAdmin() {
  $('admin-back').addEventListener('click', closeAdmin)
  $('admin-more').addEventListener('click', () => loadAdmin(admin.page + 1))
  for (const t of document.querySelectorAll('.admin-tab')) t.addEventListener('click', () => showAdminView(t.dataset.view))
  $('admin-search').addEventListener('input', () => { clearTimeout(admin.timer); admin.timer = setTimeout(() => loadAdmin(), 250) })
  $('admin-search').addEventListener('keydown', e => { if (e.key === 'Enter') loadAdmin() })
  $('admin-deleted').addEventListener('change', () => { $('admin-list').replaceChildren(); loadAdmin() })
  $('admin-ai').addEventListener('submit', e => {
    e.preventDefault()
    const change = {
      enabled: $('ai-enabled').checked, model: $('ai-model').value.trim(),
      budget: +$('ai-budget').value, price_in: +$('ai-price-in').value, price_out: +$('ai-price-out').value,
    }
    for (const k of ['openai', 'anthropic']) if ($('ai-' + k).value.trim()) change[k + '_key'] = $('ai-' + k).value.trim()
    saveAISettings(change)
  })
  for (const k of ['openai', 'anthropic']) $(`ai-${k}-clear`).addEventListener('click', () => saveAISettings({ [k + '_key']: '' }))
}

// ─── Home screen: finding and creating boards ─────────────────────────────────
const home = { scope: 'mine', page: 1, loads: 0, timer: null }
const PREVIEW_SIDE = 480

function openHome(err = '') {
  finishEdit(); closePopups()
  $('home-err').textContent = err
  $('home-back').hidden = !S.boardId
  if (!$('home').hidden) return
  $('home').hidden = false
  document.body.classList.add('at-home')
  for (const id of ['cv', 'chat']) $(id).inert = true
  $('home-search').value = ''; $('home-link').hidden = true
  if (!matchMedia('(pointer: coarse)').matches) $('home-search').focus()   // would open a phone's keyboard
  $('home-list').replaceChildren()
  loadHome()
}

function closeHome() {
  home.loads++
  $('home').hidden = true
  document.body.classList.remove('at-home')
  for (const id of ['cv', 'chat']) $(id).inert = false
}

async function loadHome(page = 1) {
  const load = ++home.loads
  clearTimeout(home.timer)
  const q = $('home-search').value.trim()
  const note = $('home-note'), more = $('home-more')
  if (page === 1) more.hidden = true
  more.disabled = true
  if (!$('home-list').children.length) note.textContent = 'Loading…'
  try {
    if (S.boardId) await settleSaves(S.boardId)   // so its preview and name are up to date
    const query = new URLSearchParams({ scope: home.scope, q, page, per_page: 24 })
    const res = await apiFetch('GET', '/whiteboards?' + query)
    if (load !== home.loads) return
    home.page = page
    const cards = res.data.map(boardCard)
    if (page === 1) $('home-list').replaceChildren(...cards)
    else $('home-list').append(...cards)
    more.hidden = page >= res.pagination.total_pages
    note.textContent = res.pagination.total ? ''
      : q ? `No boards match “${q}”.`
      : home.scope === 'mine' ? 'You have no boards yet. Create one to start drawing.'
      : 'Nothing here yet. Boards appear here once you open a link someone shared with you.'
  } catch (e) {
    if (load !== home.loads) return
    note.textContent = 'Could not load your boards: ' + (e.status ? e.message : 'the server cannot be reached.') + ' '
    note.append(makeBtn('Try again', () => loadHome(page)))
  } finally {
    if (load === home.loads) more.disabled = false
  }
}

const ACCESS_LABELS = { 'private': 'Private', 'link-shared': 'Anyone with the link', 'public': 'Listed for everyone' }

function boardCard(wb) {
  const url = '#' + encodeURIComponent(wb.slug)
  const open = e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return   // a new tab or window, as for any link
    e.preventDefault()
    if (wb.id === S.boardId) closeHome()
    else loadBoard(wb.slug)
  }

  const picture = make('a', 'card-pic')
  picture.href = url
  picture.tabIndex = -1; picture.setAttribute('aria-hidden', 'true')   // the name is the same link
  const img = make('img')
  img.loading = 'lazy'; img.alt = ''; img.draggable = false
  img.addEventListener('error', () => img.remove())
  img.src = `${API}/whiteboards/${wb.id}/export?max_side=${PREVIEW_SIDE}`
  picture.append(img)

  const name = make('a', 'card-name', wb.title)
  name.href = url; name.title = wb.title
  picture.addEventListener('click', open); name.addEventListener('click', open)

  const row = make('div', 'card-row')
  row.append(name)
  const mine = wb.owner_id === S.userId
  if (mine) {
    const rename = make('button', 'card-edit')
    rename.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 20l1-5L16 4l4 4L9 19z"/></svg>'
    const label = () => { rename.title = 'Rename'; rename.setAttribute('aria-label', `Rename ${wb.title}`) }
    label()
    rename.addEventListener('click', () => editTitle(name, wb.title, async title => {
      const show = t => { name.textContent = name.title = t }
      $('home-err').textContent = ''
      show(title)
      try {
        // An event, so anyone with the board open sees the new name too
        await apiFetch('POST', `/whiteboards/${wb.id}/events`, { events: [{ type: 'whiteboard.update', payload: { title } }] })
        wb.title = title; label()
        if (wb.id === S.boardId) setBoardTitle(title)
      } catch (e) {
        show(wb.title)
        $('home-err').textContent = 'Not renamed: ' + (e.status ? e.message : 'the server cannot be reached.')
      }
    }))
    row.append(rename)
  }

  const who = mine ? ACCESS_LABELS[wb.visibility] : 'By ' + (wb.owner_name || 'unknown') + ({ viewer: ' · View only', commenter: ' · Can comment' }[wb.role] ?? '')
  const meta = make('p', 'card-meta', `${timeAgo(wb.updated_at)} · ${who}`)
  const card = make('li', 'card')
  card.append(picture, row, meta)

  if (mine) {
    const del = make('button', 'card-edit card-del')
    del.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>'
    del.title = 'Delete'; del.setAttribute('aria-label', `Delete ${wb.title}`)
    del.addEventListener('click', () => {
      if (card.querySelector('.card-ask')) return
      const ask = make('div', 'card-ask')
      const button = (text, run) => { const b = make('button', 'btn btn-sm', text); b.type = 'button'; b.addEventListener('click', run); return b }
      const yes = button('Delete', async () => {
        yes.disabled = true
        $('home-err').textContent = ''
        try {
          await apiFetch('DELETE', `/whiteboards/${wb.id}`)
          if (wb.id === S.boardId) leaveBoard('')
          loadHome()
        } catch (e) {
          yes.disabled = false
          $('home-err').textContent = 'Not deleted: ' + (e.status ? e.message : 'the server cannot be reached.')
        }
      })
      yes.classList.add('btn-danger')
      const no = button('Cancel', () => { ask.remove(); meta.hidden = false; del.focus() })
      ask.append(make('p', '', 'Delete this board for everyone?'), yes, no)
      meta.hidden = true
      card.append(ask)
      no.focus()
    })
    row.append(del)
  }
  return card
}

function timeAgo(iso) {
  const secs = (new Date(iso) - Date.now()) / 1000
  const fmt = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]]) {
    if (unit === 'day' && secs < -30 * size) return new Date(iso).toLocaleDateString()
    if (secs <= -size) return fmt.format(Math.ceil(secs / size), unit)
  }
  return 'Just now'
}

// A pasted address of a board here, or its id
function refFromLink(text) {
  if (/^wb_[0-9a-f]+$/.test(text)) return text
  try {
    const url = new URL(text)
    return /^https?:$/.test(url.protocol) ? decodeURIComponent(url.hash.slice(1)) : ''
  } catch { return '' }
}

function initSnap() {
  $('btn-grid').setAttribute('aria-pressed', S.grid)
  $('btn-grid').addEventListener('click', () => setGrid(!S.grid))
  $('snap-check').addEventListener('change', () => { S.snap = $('snap-check').checked; syncUI() })
}

function initHome() {
  const search = $('home-search')
  const openLink = () => { const ref = refFromLink(search.value.trim()); if (ref) loadBoard(ref); return ref }
  $('btn-boards').addEventListener('click', () => openHome())
  $('home-back').addEventListener('click', closeHome)
  $('btn-new').addEventListener('click', createBoard)
  $('home-new').addEventListener('click', createBoard)
  $('home-more').addEventListener('click', () => loadHome(home.page + 1))
  $('home-link').addEventListener('click', openLink)
  $('board-title').addEventListener('click', () => {
    const boardId = S.boardId
    editTitle($('board-title'), S.boardTitle, title => {
      if (S.boardId !== boardId) return
      setBoardTitle(title)
      postEvent({ type: 'whiteboard.update', payload: { title } })
    })
  })
  search.addEventListener('input', () => {
    clearTimeout(home.timer)
    const link = !!refFromLink(search.value.trim())
    $('home-link').hidden = !link
    if (!link) home.timer = setTimeout(() => loadHome(), 200)
  })
  search.addEventListener('keydown', e => { if (e.key === 'Enter' && !openLink()) loadHome() })
  for (const tab of document.querySelectorAll('.home-tab')) tab.addEventListener('click', () => {
    home.scope = tab.dataset.scope
    for (const t of document.querySelectorAll('.home-tab')) t.setAttribute('aria-pressed', t === tab)
    $('home-list').replaceChildren()
    loadHome()
  })
}

async function createBoard() {
  const buttons = [$('btn-new'), $('home-new')]
  for (const b of buttons) b.disabled = true
  try {
    const wb = await apiFetch('POST', '/whiteboards', { title: 'Untitled Board', visibility: 'private' })
    await loadBoard(wb.id)
  } catch (e) {
    openHome('Could not create a board: ' + (e.status ? e.message : 'the server cannot be reached.'))
  }
  for (const b of buttons) b.disabled = false
}

// ─── Sharing ──────────────────────────────────────────────────────────────────
const ROLE_LABELS = { viewer: 'Can view', commenter: 'Can comment', editor: 'Can edit' }

function shareHint() {
  const can = { viewer: 'only view', commenter: 'view and comment on', editor: 'view and edit' }[S.linkRole]
  if (S.visibility === 'private') return 'Only you and the people above can open this board.'
  return S.visibility === 'public' ? `Everyone with an account can find this board and ${can} it.`
                                   : `Anyone with an account and the link can ${can} this board.`
}

function roleSelect(role, label) {
  const select = make('select', 'modal-in')
  select.setAttribute('aria-label', label)
  for (const [value, text] of Object.entries(ROLE_LABELS))
    select.add(new Option(text, value))
  select.value = role
  return select
}

function showShare() {
  $('share-select').value = S.visibility
  $('share-role').replaceChildren(...roleSelect(S.linkRole, '').options)
  $('share-role').value = S.linkRole
  $('share-role').hidden = S.visibility === 'private'
  $('share-hint').textContent = shareHint()
  $('share-link').value = location.href
}

// Runs a change made in the Share window, then shows how things now stand
async function changeShare(change) {
  const boardId = S.boardId
  $('share-err').textContent = ''
  $('share-body').disabled = true
  try { await change(boardId) }
  catch (e) { $('share-err').textContent = 'Not changed: ' + (e.status ? e.message : 'the server cannot be reached.') }
  $('share-body').disabled = false
  if (S.boardId === boardId) { showShare(); await loadPeople() }
}

async function loadPeople() {
  const boardId = S.boardId, path = `/whiteboards/${boardId}/members`
  let people
  try { people = await apiFetch('GET', path) }
  catch (e) { $('share-err').textContent ||= 'Could not load who has access.'; return }
  if (S.boardId !== boardId) return
  $('share-people').replaceChildren(...people.map(p => {
    const set = change => changeShare(() => apiFetch('PUT', path, { user: p.username, role: p.role, can_use_agent: p.can_use_agent, ...change }))
    const row = make('li'), role = roleSelect(p.role, `What ${p.username} can do`)
    role.addEventListener('change', () => set({ role: role.value }))
    const remove = make('button', 'btn', 'Remove')
    remove.type = 'button'; remove.setAttribute('aria-label', `Remove ${p.username}`)
    remove.addEventListener('click', () => changeShare(() => apiFetch('DELETE', `${path}/${p.user_id}`)))
    row.append(make('span', 'share-name', p.username), role, remove)
    if (CHAT_ON && p.role === 'editor') {
      const label = make('label', 'share-agent', 'Can use the agent'), box = make('input')
      box.type = 'checkbox'; box.checked = p.can_use_agent
      box.addEventListener('change', () => set({ can_use_agent: box.checked }))
      label.prepend(box)
      row.append(label)
    }
    return row
  }))
}

function initShare() {
  $('btn-share').addEventListener('click', () => {
    $('share-err').textContent = $('share-note').textContent = ''; $('share-copy').textContent = 'Copy link'
    $('share-delete').classList.remove('sure'); $('share-delete').textContent = 'Delete board'
    $('share-people').replaceChildren(); $('share-add').reset()
    showShare(); $('share').showModal(); loadPeople()
  })
  $('share-delete').addEventListener('click', async () => {
    const b = $('share-delete'), boardId = S.boardId, title = S.boardTitle
    if (!b.classList.contains('sure')) { b.classList.add('sure'); b.textContent = 'Delete for everyone?'; return }
    b.disabled = true; $('share-err').textContent = ''
    try {
      await apiFetch('DELETE', `/whiteboards/${boardId}`)
      $('share').close()
      if (S.boardId === boardId) leaveBoard(`“${title}” was deleted.`)
    } catch (e) {
      $('share-err').textContent = 'Not deleted: ' + (e.status ? e.message : 'the server cannot be reached.')
    }
    b.disabled = false
  })
  $('share-add').addEventListener('submit', e => {
    e.preventDefault()
    changeShare(async boardId => {
      const added = await apiFetch('PUT', `/whiteboards/${boardId}/members`, { user: $('share-user').value, role: $('share-user-role').value })
      $('share-add').reset()
      $('share-note').textContent = added.emailed ? `We emailed ${added.username} a link.` : ''
    })
  })
  const patch = body => changeShare(async boardId => {
    const wb = await apiFetch('PATCH', `/whiteboards/${boardId}`, body)
    S.visibility = wb.visibility; S.linkRole = wb.link_role
  })
  $('share-select').addEventListener('change', e => patch({ visibility: e.target.value }))
  $('share-role').addEventListener('change', e => patch({ link_role: e.target.value }))
  $('share-copy').addEventListener('click', async () => {
    $('share-link').select()
    try { await navigator.clipboard.writeText($('share-link').value) }
    catch { document.execCommand('copy') }   // plain-http pages have no clipboard API
    $('share-copy').textContent = 'Copied'
  })
}

// ─── Fit to screen ────────────────────────────────────────────────────────────
function fitAll(maxScale = 4) {
  const boxes = liveEls().map(elBounds).filter(Boolean)
  S.cam = { x: 0, y: 0, scale: 1 }
  if (boxes.length) {
    const b = unionBox(boxes), [cw, ch] = viewSize(), pad = 80
    const scale = Math.max(0.02, Math.min((cw - pad * 2) / (b.w || 100), (ch - pad * 2) / (b.h || 100), maxScale))
    S.cam = { scale, x: cw / 2 - (b.x + b.w / 2) * scale, y: ch / 2 - (b.y + b.h / 2) * scale }
  }
  viewChanged()
}

// ─── Export as image ──────────────────────────────────────────────────────────
const EXPORT_PAD = 40, EXPORT_SCALE = 2
const EXPORT_MAX_SIDE = 8192, EXPORT_MAX_AREA = 16e6   // iOS cannot make larger canvases

// elBounds, widened to cover everything that is actually painted
function paintedBounds(el) {
  const b = elBounds(el), d = el.data
  if (b && d.kind === 'arrow') {
    const head = Math.max(10, (d.style?.width ?? d.width ?? 2) * 4) / 2
    b.x -= head; b.y -= head; b.w += head * 2; b.h += head * 2
  }
  return b
}

function renderExport() {
  const els = [...S.elements.values()].filter(el => !el.deleted).sort((a, b) => a.z_index - b.z_index)
  const cvs = document.createElement('canvas'), ctx = cvs.getContext('2d')
  const visible = els.filter(el => !isEraserMark(el))
  const boxes = (visible.length ? visible : els).map(paintedBounds).filter(Boolean)
  if (!boxes.length) return null

  const x = Math.min(...boxes.map(b => b.x)) - EXPORT_PAD
  const y = Math.min(...boxes.map(b => b.y)) - EXPORT_PAD
  const w = Math.max(...boxes.map(b => b.x + b.w)) + EXPORT_PAD - x
  const h = Math.max(...boxes.map(b => b.y + b.h)) + EXPORT_PAD - y
  const scale = Math.min(EXPORT_SCALE, EXPORT_MAX_SIDE / w, EXPORT_MAX_SIDE / h, Math.sqrt(EXPORT_MAX_AREA / (w * h)))

  cvs.width  = Math.max(1, Math.floor(w * scale))
  cvs.height = Math.max(1, Math.floor(h * scale))
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, cvs.width, cvs.height)
  ctx.scale(scale, scale)
  ctx.translate(-x, -y)
  for (const el of els) renderEl(ctx, el)
  return cvs
}

async function exportImage() {
  const btn = $('btn-export')
  try {
    await Promise.all(liveEls().filter(el => el.type === 'image').map(el => loadPicture(el.data.image).done))
    const cvs = renderExport()
    const blob = cvs && await new Promise(done => cvs.toBlob(done, 'image/png'))
    if (!blob) throw new Error('could not create the image')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = ((S.boardTitle || '').replace(/[\\/:*?"<>|\x00-\x1f]+/g, ' ').trim() || 'whiteboard') + '.png'
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 60000)
  } catch (e) {
    console.error('export failed', e)
    btn.textContent = 'Export failed'
    setTimeout(() => { btn.textContent = 'Export' }, 3000)
  }
}

// ─── Keyboard ─────────────────────────────────────────────────────────────────
const isTyping = el => !!el.closest?.('textarea, select, #chat, [contenteditable], input:not([type=range], [type=color], [type=checkbox])')
const boardHasKeys = target => S.boardId && $('home').hidden && $('admin').hidden && !document.querySelector('dialog[open]') && !isTyping(target)
const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }

document.addEventListener('keydown', e => {
  if (e.target.closest?.('dialog')) return
  if (!$('admin').hidden) {
    const clearing = e.target === $('admin-search') && e.target.value
    if (e.key === 'Escape' && !clearing && !e.target.closest?.('.adm-ask')) closeAdmin()
    return
  }
  if (!$('home').hidden) {
    const clearing = e.target === $('home-search') && e.target.value   // Esc empties the search box first
    if (e.key === 'Escape' && S.boardId && !clearing) closeHome()
    return
  }
  if (!boardHasKeys(e.target)) return
  const onControl = e.target.closest?.('button, a, input, [tabindex]')   // reached with Tab; it uses some keys itself
  if (e.key === 'Escape') {
    if (ptr.active) cancelGesture()
    else if (!closePopups()) { S.selected.clear(); drawSelectionOverlay() }
    return
  }
  if (e.key === ' ') {
    if (onControl) return
    e.preventDefault()
    S.spaceDown = true
    if (!ptr.active) overCvs.style.cursor = 'grab'
    return
  }
  if (ptr.active) return   // finish the stroke or drag first

  if (e.ctrlKey || e.metaKey) {
    const keys = {
      z: e.shiftKey ? redo : undo, y: redo, d: duplicate, a: selectAll,
      '=': () => zoomCentre(1.2), '+': () => zoomCentre(1.2), '-': () => zoomCentre(1 / 1.2), 0: () => fitAll(),
    }
    const run = !e.altKey && Object.hasOwn(keys, e.key.toLowerCase()) && keys[e.key.toLowerCase()]
    if (run) { e.preventDefault(); run() }
    return
  }
  if (e.altKey) return
  const n = selectedLive().length
  if (n && (e.key === 'Delete' || e.key === 'Backspace')) { e.preventDefault(); deleteSelected(); return }
  if (n && ARROWS[e.key] && e.target.type !== 'range') {
    e.preventDefault()
    const [x, y] = ARROWS[e.key], step = e.shiftKey ? 10 : 1
    nudge(x * step, y * step)
    return
  }
  if (n === 1 && e.key === 'Enter' && !onControl) {
    const el = S.elements.get(selectedLive()[0])
    if (el.type === 'text') { e.preventDefault(); openText(el.data.x, el.data.y, el) }
    return
  }
  if (e.key === ']') { arrange(true); return }
  if (e.key === '[') { arrange(false); return }
  if (e.key.toLowerCase() === 'i' && canEdit()) { $('image-in').click(); return }
  if (e.key === '?') { $('keys').showModal(); return }
  if (e.key.toLowerCase() === 'g') { setGrid(!S.grid); return }
  const t = TOOL_KEYS[e.key.toLowerCase()]
  if (t) { e.preventDefault(); selectTool(t) }   // or the letter would land in a text box
})
document.addEventListener('keyup', e => { if (e.key === ' ') releaseSpace() })
addEventListener('blur', releaseSpace)

function releaseSpace() {
  if (!S.spaceDown) return
  S.spaceDown = false
  if (!S.panning) overCvs.style.cursor = getCursor()
}

// After a mouse click, controls give the keyboard back to the board
document.addEventListener('click', e => {
  if (e.detail) e.target.closest?.('#hdr button, #cv button, #cv input:not([type=color])')?.blur()
}, true)

// ─── Tool selection ───────────────────────────────────────────────────────────
function selectTool(t, lock = false) {
  finishEdit()
  if (!canEdit() && !(t === 'comment' && canComment())) t = 'pan'
  if (t !== 'select') S.selected.clear()
  S.tool = t; S.lock = lock
  overCvs.style.cursor = getCursor()
  drawSelectionOverlay()
}

function selectAll() {
  if (!canEdit()) return
  selectTool('select')
  for (const el of liveEls()) S.selected.add(el.element_id)
  drawSelectionOverlay()
}

function getCursor() {
  if (S.spaceDown || S.tool === 'pan')    return 'grab'
  if (S.tool === 'text')                  return 'text'
  if (S.tool === 'select')                return 'default'
  if (S.tool === 'eraser')                return 'none'
  return 'crosshair'
}

// ─── UI helpers ───────────────────────────────────────────────────────────────
function setDot(state) {
  const d = $('conn-dot'); d.className = 'conn-dot ' + state
  d.title = state === 'online' ? 'Connected' : state === 'connecting' ? 'Connecting…' : 'Disconnected'
}

// ─── Style panel ──────────────────────────────────────────────────────────────
function canFill(el) {
  return el.type === 'shape' ? ['rect', 'ellipse'].includes(el.data.kind)
       : el.type === 'stroke' && !isEraserMark(el)
}

function getFill(el) { return (el.type === 'shape' ? el.data.style?.fill : el.data.fill) || 'transparent' }

const styled = () => selectedLive().map(eid => S.elements.get(eid)).filter(el => geomBox(el) && !isEraserMark(el))

function canStyle(el, key) {
  if (el.type === 'image') return key === 'opacity'
  if (key === 'fill') return canFill(el)
  if (key === 'textSize') return el.type === 'text'
  return key === 'strokeWidth' || key === 'markerWidth' ? el.type !== 'text' : true
}

function getStyle(el, key) {
  const d = el.data
  if (key === 'fill') return getFill(el)
  if (key === 'color') return d.style?.stroke ?? d.color ?? '#1e1e1e'
  if (key === 'opacity') return d.opacity ?? 1
  return key === 'textSize' ? d.size || 18 : d.style?.width ?? d.width ?? 2
}

function withStyle(el, key, v) {
  const d = el.data, shape = el.type === 'shape'
  if (key === 'fill')  return shape ? { ...d, style: { ...d.style, fill: v } } : { ...d, fill: v }
  if (key === 'color') return shape ? { ...d, color: v, style: { ...d.style, stroke: v } } : { ...d, color: v }
  if (key === 'opacity')  return { ...d, opacity: v }
  if (key === 'textSize') return { ...d, size: v }
  return shape ? { ...d, style: { ...d.style, width: v } } : { ...d, width: v }
}

// The controls that apply now, as [names, first selected element or null]
function currentProps() {
  const els = styled()
  if (!els.length) return [S.selected.size ? [] : TOOL_PROPS[S.tool], null]
  const line = els.find(el => canStyle(el, 'strokeWidth'))
  const size = !line ? 'textSize' : line.data.tool === 'marker' ? 'markerWidth' : 'strokeWidth'
  return [['color', 'fill', size, 'opacity'].filter(key => els.some(el => canStyle(el, key))), els]
}

// Restyles the selection, and whatever is drawn next
function setStyle(key, value) {
  const els = styled().filter(el => canStyle(el, key))
  if (key !== 'opacity' || els[0]?.data.tool !== 'marker') S[key] = value
  if (pending?.key !== key) {
    finishEdit()
    const orig = new Map(els.map(el => [el.element_id, elState(el)]))
    pending = { key, commit: () => record(changedSince(orig)) }
  }
  for (const el of els) el.data = withStyle(el, key, value)
  renderAll(); drawSelectionOverlay()
}

let sizeKey = 'strokeWidth', uiState = ''

// Makes every control match the tool, the selection and the history
function syncUI() {
  const n = selectedLive().length
  const [props, els] = currentProps()
  const value = key => {
    const el = els?.find(el => canStyle(el, key))
    return el ? getStyle(el, key) : S[key]
  }
  const size = props.find(p => SIZE_RANGE[p])
  const state = {
    n, props, tool: S.tool, lock: S.lock, undo: !!S.undoStack.length, redo: !!S.redoStack.length,
    color: String(value('color')).toLowerCase(), fill: String(value('fill')).toLowerCase(), snap: S.snap,
    size: size && value(size), opacity: value('opacity'),
    kept: n > 0 && !selectedLive().some(eid => canDelete(S.elements.get(eid))),
  }
  const key = JSON.stringify(state)
  if (key === uiState) return
  uiState = key

  for (const b of document.querySelectorAll('[data-tool]')) {
    b.setAttribute('aria-pressed', b.dataset.tool === S.tool)
    b.classList.toggle('locked', S.lock && b.dataset.tool === S.tool)
  }
  const shape = SHAPES.includes(S.tool)
  if (shape || !$('btn-shapes').firstChild)
    $('btn-shapes').replaceChildren(document.querySelector(`[data-tool=${shape ? S.tool : 'rect'}] svg`).cloneNode(true))
  $('btn-shapes').setAttribute('aria-pressed', shape)
  $('btn-undo').disabled = !state.undo; $('btn-redo').disabled = !state.redo

  $('sel-bar').hidden = !n
  $('btn-delete').disabled = state.kept
  $('btn-delete').title = state.kept ? 'Only the board’s owner can delete other people’s work' : ''
  $('btn-delete-lbl').textContent = n > 1 ? `Delete ${n} items` : 'Delete'

  $('props').hidden = $('btn-style').disabled = !props.length
  $('p-color').hidden = !props.includes('color')
  $('p-fill').hidden = !props.includes('fill')
  $('p-opacity').hidden = !props.includes('opacity')
  $('p-snap').hidden = !props.includes('snap')
  $('snap-lbl').textContent = { rect: 'Square', ellipse: 'Circle' }[S.tool] ?? 'Snap to 45°'
  $('snap-check').checked = S.snap
  $('p-size').hidden = !size
  showSwatches('palette', state.color); showSwatches('fill-palette', state.fill)
  $('style-dot').style.background = state.color
  $('op-slider').value = Math.round(state.opacity * 100)
  $('op-val').textContent = Math.round(state.opacity * 100) + '%'
  if (size) {
    sizeKey = size
    const slider = $('w-slider')
    ;[slider.min, slider.max] = SIZE_RANGE[size]
    slider.value = state.size
    $('w-val').textContent = Math.round(state.size)
    $('w-lbl').textContent = size === 'textSize' ? 'Text size' : 'Size'
  }
}

function showSwatches(id, color) {
  let known = false
  for (const b of $(id).querySelectorAll('button')) {
    known ||= b.dataset.c === color
    b.setAttribute('aria-pressed', b.dataset.c === color)
  }
  const custom = $(id).querySelector('.custom')
  custom.classList.toggle('active', !known)
  if (/^#[0-9a-f]{6}$/.test(color)) custom.firstChild.value = color
}

function addSwatches(id, colors, key, inputId) {
  for (const [c, name] of Object.entries(colors)) {
    const b = make('button', c === 'transparent' ? 'swatch none' : 'swatch')
    if (c !== 'transparent') b.style.background = c
    b.dataset.c = c; b.title = name; b.setAttribute('aria-label', name)
    b.addEventListener('click', () => { setStyle(key, c); finishEdit() })
    $(id).append(b)
  }
  const label = make('label', 'swatch custom'), input = make('input')
  input.type = 'color'; input.id = inputId
  label.title = 'Custom colour'; input.setAttribute('aria-label', 'Custom colour')
  input.addEventListener('input', () => setStyle(key, input.value))
  input.addEventListener('change', () => { setStyle(key, input.value); finishEdit(); input.blur() })
  label.append(input)
  $(id).append(label)
}

// On small screens, shapes and style open above the toolbar
function closePopups(except) {
  let closed = false
  for (const [panel, btn] of [['shapes', 'btn-shapes'], ['props', 'btn-style']]) {
    if (panel === except || !$(panel).classList.contains('open')) continue
    $(panel).classList.remove('open'); $(btn).setAttribute('aria-expanded', false)
    closed = true
  }
  return closed
}

function initTools() {
  addSwatches('palette', PALETTE_COLORS, 'color', 'color-custom')
  addSwatches('fill-palette', FILL_COLORS, 'fill', 'fill-color')
  for (const b of document.querySelectorAll('[data-tool]')) {
    b.addEventListener('click', () => { selectTool(b.dataset.tool); closePopups() })
    if (SHAPES.includes(b.dataset.tool) || b.dataset.tool === 'text')
      b.addEventListener('dblclick', () => selectTool(b.dataset.tool, true))
  }
  for (const [panel, btn] of [['shapes', 'btn-shapes'], ['props', 'btn-style']])
    $(btn).addEventListener('click', () => {
      closePopups(panel)
      $(btn).setAttribute('aria-expanded', $(panel).classList.toggle('open'))
    })

  $('w-slider').addEventListener('input', e => setStyle(sizeKey, +e.target.value))
  $('op-slider').addEventListener('input', e => setStyle('opacity', +e.target.value / 100))
  for (const id of ['w-slider', 'op-slider']) $(id).addEventListener('change', finishEdit)

  const buttons = {
    'btn-zoom-in': () => zoomCentre(1.2), 'btn-zoom-out': () => zoomCentre(1 / 1.2), 'zoom-lbl': () => zoomCentre(1 / S.cam.scale),
    'btn-fit': () => fitAll(), 'btn-back': () => fitAll(1), 'btn-undo': undo, 'btn-redo': redo, 'btn-keys': () => $('keys').showModal(),
    'btn-dup': duplicate, 'btn-front': () => arrange(true), 'btn-rear': () => arrange(false), 'btn-delete': deleteSelected,
  }
  for (const [id, run] of Object.entries(buttons)) $(id).addEventListener('click', run)
}

// ─── Canvas resize ────────────────────────────────────────────────────────────
function resizeCvs() {
  const [w, h] = viewSize()
  dpr = Math.min(devicePixelRatio || 1, 3)
  for (const c of [bgCvs, mainCvs, overCvs]) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr) }
  viewChanged()
}
const ro = new ResizeObserver(resizeCvs)
ro.observe(cvArea)
function watchDensity() {   // changes when the window moves to another screen
  matchMedia(`(resolution: ${devicePixelRatio}dppx)`).addEventListener('change', () => { resizeCvs(); watchDensity() }, { once: true })
}
watchDensity()

// ─── Init ─────────────────────────────────────────────────────────────────────
async function init() {
  initTools()
  initClipboard()
  initImages()
  initComments()
  resizeCvs()

  initChat()

  // Saving
  $('save-btn').addEventListener('click', () => {
    if (saves.queue.length) { sendSaves(); return }
    saves.lost = 0; showSaveState()
  })
  addEventListener('online', () => { if (saves.timer) sendSaves() })
  addEventListener('beforeunload', e => { finishEdit(); if (saves.queue.length) e.preventDefault() })

  // Board mgmt
  $('btn-export').addEventListener('click', exportImage)
  initHome()
  initSnap()
  initAdmin()

  // Account
  initShare()
  initAccount()
  await initAuth()

  // The address says which board to show; following a link or going back changes it
  addEventListener('hashchange', () => {
    const ref = hashRef()
    if (!ref) openHome()
    else if (ref !== S.slug) loadBoard(ref)
    else closeHome()
  })
  const ref = hashRef()
  if (ref) await loadBoard(ref)
  else openHome()
  welcomeUpgrade()
}

init()
