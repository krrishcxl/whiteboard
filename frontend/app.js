'use strict'

// ─── Config ───────────────────────────────────────────────────────────────────
const API = '/api/v1'
const WS_PROTO = location.protocol === 'https:' ? 'wss:' : 'ws:'
const WS_ORIGIN = `${WS_PROTO}//${location.host}`

const PALETTE_COLORS = [
  '#1e1e1e','#e03131','#2f9e44','#1971c2','#f08c00',
  '#9c36b5','#099268','#c2255c','#868e96','#ffffff',
]
const TOOL_KEYS = {
  s:'select', h:'pan', p:'pen', m:'marker', e:'eraser',
  r:'rect', o:'ellipse', l:'line', a:'arrow', t:'text',
}
const CURSOR_COLORS = ['#e03131','#1971c2','#2f9e44','#f08c00','#9c36b5','#099268']

// ─── State ────────────────────────────────────────────────────────────────────
const S = {
  userId: null, username: null, hasPassword: true, linked: [],
  allowSignup: false, providers: [],
  sent: new Set(),   // ids of events made in this tab
  boardId: null, boardTitle: null, slug: null, owned: false, lastSeq: 0,
  elements: new Map(),
  cam: { x: 0, y: 0, scale: 1 },
  tool: 'pen', color: '#1e1e1e', strokeWidth: 3, opacity: 1.0, fill: 'transparent',
  drawing: false, panning: false, panStart: null,
  pts: [], shapeStart: null, currentId: null,
  ws: null, wsReady: false,
  undoStack: [],   // [{type:'create'|'delete'|'move'|'change', ...}]
  redoStack: [],
  cursorColors: new Map(),
  spaceDown: false,
  // select tool
  selected: new Set(),
  textTap: false,
  selectDrag: null,  // { lastWx, lastWy, totalDx, totalDy }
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
  S.hasPassword = user.has_password; S.linked = user.linked
  $('btn-account').hidden = false
  $('btn-account').textContent = user.username[0].toUpperCase()
  $('btn-account').title = 'Signed in as ' + user.username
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
  $('account').showModal()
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
    method, headers: { 'Content-Type': 'application/json' },
    signal: timeout ? AbortSignal.timeout(timeout) : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401 && !path.startsWith('/auth/')) {
    await requireLogin()   // the session has ended; carry on once signed in again
    return apiFetch(method, path, body, { timeout })
  }
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw Object.assign(new Error(e?.error?.message || `HTTP ${res.status}`), { status: res.status })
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
  S.undoStack.push(action)
  S.redoStack = []          // new action invalidates redo history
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
function connectWS(boardId) {
  if (S.ws) { try { S.ws.close() } catch(_){} S.ws = null }
  setDot('connecting')

  const ws = new WebSocket(`${WS_ORIGIN}${API}/whiteboards/${boardId}/ws`)
  S.ws = ws

  ws.onopen = () => {
    if (saves.timer) sendSaves()   // the server is back
    ws.send(JSON.stringify({ type: 'subscribe', since_seq: S.lastSeq }))
    setDot('online')
    S.wsReady = true
  }
  ws.onclose = async e => {
    if (S.ws !== ws) return   // already replaced by a newer connection
    S.wsReady = false
    setDot('offline')
    if (e.code === 4004) { leaveBoard('This board was deleted or is no longer shared with you.'); return }
    if (e.code === 4001) await requireLogin()
    else await new Promise(r => setTimeout(r, 3000))
    if (S.ws === ws) connectWS(boardId)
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
    } else if (msg.type === 'error') {
      console.error('server refused a message', msg.error)
    }
  }
}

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
      element_id: eid, type: p.type || 'stroke',
      created_at: ts, updated_at: ts,
      deleted: false, z_index: p.z_index ?? S.elements.size,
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
    element_id: eid, type,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
    deleted: false, z_index, data: { ...data }, seq: null,
  })
}

// ─── Rendering ────────────────────────────────────────────────────────────────
function clearCtx(ctx, cvs) {
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, cvs.width, cvs.height)
}

function applyCam(ctx) {
  ctx.translate(S.cam.x, S.cam.y)
  ctx.scale(S.cam.scale, S.cam.scale)
}

function renderBg() {
  clearCtx(bgCtx, bgCvs)
  bgCtx.fillStyle = '#ffffff'
  bgCtx.fillRect(0, 0, bgCvs.width, bgCvs.height)

  if (S.cam.scale > 0.2) {
    const gs = 24 * S.cam.scale
    const ox = ((S.cam.x % gs) + gs) % gs
    const oy = ((S.cam.y % gs) + gs) % gs
    const r  = Math.min(1.4, 0.75 * S.cam.scale)
    bgCtx.fillStyle = '#d0d0d0'
    for (let x = ox - gs; x < bgCvs.width + gs; x += gs)
      for (let y = oy - gs; y < bgCvs.height + gs; y += gs) {
        bgCtx.beginPath()
        bgCtx.arc(x, y, r, 0, Math.PI * 2)
        bgCtx.fill()
      }
  }
}

function renderAll() {
  clearCtx(mainCtx, mainCvs)
  mainCtx.save()
  applyCam(mainCtx)
  const sorted = [...S.elements.values()]
    .filter(el => !el.deleted)
    .sort((a, b) => a.z_index - b.z_index)
  for (const el of sorted) renderEl(mainCtx, el)
  mainCtx.restore()
  updateDeleteBtn()
  $('btn-export').disabled = !sorted.length
}

function clearOver() { clearCtx(overCtx, overCvs); updateDeleteBtn() }

function selectedLive() {
  return [...S.selected].filter(eid => S.elements.has(eid) && !S.elements.get(eid).deleted)
}

// Touch screens have no Delete key, so CSS shows this button there
function updateDeleteBtn() {
  const n = selectedLive().length
  $('btn-delete').hidden = !n
  $('btn-delete-lbl').textContent = n > 1 ? `Delete ${n} items` : 'Delete'
}

function deleteSelected() {
  const element_ids = selectedLive()
  if (element_ids.length) {
    pushAction({ type: 'delete', snapshots: element_ids.map(snapshotEl) })
    for (const eid of element_ids) S.elements.get(eid).deleted = true
    postEvent({ type: 'element.delete', payload: { element_ids } })
  }
  S.selected.clear(); renderAll(); clearOver()
}

function renderEl(ctx, el) {
  ctx.save()
  ctx.globalAlpha = el.data.opacity ?? 1.0
  if (el.type === 'stroke') drawStroke(ctx, el.data)
  else if (el.type === 'shape')  drawShape(ctx, el.data)
  else if (el.type === 'text')   drawText(ctx, el.data)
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

function drawArrow(ctx, x1, y1, x2, y2, lw, color) {
  const hl  = Math.max(10, lw * 4)
  const ang = Math.atan2(y2 - y1, x2 - x1)
  ctx.strokeStyle = ctx.fillStyle = color
  ctx.lineWidth   = lw
  ctx.lineCap     = 'round'
  ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(x2, y2)
  ctx.lineTo(x2 - hl * Math.cos(ang - Math.PI / 6), y2 - hl * Math.sin(ang - Math.PI / 6))
  ctx.lineTo(x2 - hl * Math.cos(ang + Math.PI / 6), y2 - hl * Math.sin(ang + Math.PI / 6))
  ctx.closePath(); ctx.fill()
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
  S.cam.scale = Math.min(20, Math.max(0.05, prev * factor))
  S.cam.x = cx - (cx - S.cam.x) * (S.cam.scale / prev)
  S.cam.y = cy - (cy - S.cam.y) * (S.cam.scale / prev)
  renderBg(); renderAll(); drawSelectionOverlay(); updateZoomLbl()
}

function updateZoomLbl() { $('zoom-lbl').textContent = Math.round(S.cam.scale * 100) + '%' }

// ─── Select tool helpers ──────────────────────────────────────────────────────
function elBounds(el) {
  const d = el.data
  if (el.type === 'stroke') {
    if (!d.points?.length) return null
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
    for (const [x, y] of d.points) {
      minX = Math.min(minX, x); maxX = Math.max(maxX, x)
      minY = Math.min(minY, y); maxY = Math.max(maxY, y)
    }
    const pad = (d.width || 2) / 2
    return { x: minX - pad, y: minY - pad, w: maxX - minX + pad * 2, h: maxY - minY + pad * 2 }
  }
  if (el.type === 'shape') {
    const lw = (d.style?.width ?? d.width ?? 2) / 2
    if (d.kind === 'rect' || d.kind === 'ellipse') {
      return {
        x: Math.min(d.x, d.x + d.w) - lw, y: Math.min(d.y, d.y + d.h) - lw,
        w: Math.abs(d.w) + lw * 2,         h: Math.abs(d.h) + lw * 2,
      }
    }
    if (d.kind === 'line' || d.kind === 'arrow') {
      const pad = lw + 6
      return {
        x: Math.min(d.x, d.x + d.w) - pad, y: Math.min(d.y, d.y + d.h) - pad,
        w: Math.abs(d.w) + pad * 2,          h: Math.abs(d.h) + pad * 2,
      }
    }
  }
  if (el.type === 'text') {
    const sz = d.size || 18
    const lines = (d.content || '').split('\n')
    return { x: d.x, y: d.y, w: lines.reduce((m, l) => Math.max(m, l.length), 0) * sz * 0.6, h: lines.length * sz * 1.35 }
  }
  return null
}

function hitTest(wx, wy, tolPx = 6) {
  const tol = tolPx / S.cam.scale
  return [...S.elements.values()]
    .filter(el => !el.deleted)
    .sort((a, b) => b.z_index - a.z_index)
    .find(el => {
      const b = elBounds(el)
      return b && wx >= b.x - tol && wx <= b.x + b.w + tol
                && wy >= b.y - tol && wy <= b.y + b.h + tol
    }) ?? null
}

function drawSelectionOverlay() {
  clearOver()
  if (!S.selected.size) return
  overCtx.save()
  applyCam(overCtx)
  for (const eid of S.selected) {
    const el = S.elements.get(eid)
    if (!el || el.deleted) continue
    const b = elBounds(el)
    if (!b) continue
    const pad  = 6  / S.cam.scale
    const lw   = 1.5 / S.cam.scale
    const dash = 5  / S.cam.scale
    const hs   = 7  / S.cam.scale
    overCtx.strokeStyle = '#5c6bc0'
    overCtx.lineWidth   = lw
    overCtx.setLineDash([dash, dash])
    overCtx.strokeRect(b.x - pad, b.y - pad, b.w + pad * 2, b.h + pad * 2)
    overCtx.setLineDash([])
    for (const [hx, hy] of [
      [b.x - pad,       b.y - pad],       [b.x + b.w + pad, b.y - pad],
      [b.x - pad,       b.y + b.h + pad], [b.x + b.w + pad, b.y + b.h + pad],
    ]) {
      overCtx.fillStyle = '#fff'; overCtx.strokeStyle = '#5c6bc0'
      overCtx.fillRect(hx - hs/2, hy - hs/2, hs, hs)
      overCtx.strokeRect(hx - hs/2, hy - hs/2, hs, hs)
    }
  }
  overCtx.restore()
}

// ─── Pointer input (mouse, touch, stylus) ─────────────────────────────────────
// One pointer at a time drives the current tool; two fingers pan and zoom.
const ptr = {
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
  if (!S.textTap) return
  S.textTap = false
  openTextInput(...worldPt(e))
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
  document.activeElement?.blur()   // commits an open text box and hides the phone keyboard
  try { overCvs.setPointerCapture(e.pointerId) } catch (_) {}
  ptr.active = { id: e.pointerId, type: e.pointerType, x: e.clientX, y: e.clientY, moved: 0 }
  onDown(e)
}

function onPointerMove(e) {
  if (ptr.touches.has(e.pointerId)) ptr.touches.set(e.pointerId, { x: e.clientX, y: e.clientY })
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
  if (S.selectDrag) applyMoveLocally([...S.selected], -S.selectDrag.totalDx, -S.selectDrag.totalDy)
  S.drawing = S.panning = S.textTap = false
  S.panStart = S.currentId = S.selectDrag = null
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

  if (S.tool === 'text') { S.textTap = true; return }

  if (S.tool === 'select') {
    const [wx, wy] = worldPt(e)
    const hit = hitTest(wx, wy, e.pointerType === 'touch' ? 14 : 6)
    if (hit) {
      if (!e.shiftKey) S.selected.clear()
      S.selected.add(hit.element_id)
      if (canFill(hit)) showFill(getFill(hit))
      S.selectDrag = { lastWx: wx, lastWy: wy, totalDx: 0, totalDy: 0 }
    } else {
      S.selected.clear()
      S.selectDrag = null
      clearOver()
    }
    drawSelectionOverlay()
    return
  }

  S.drawing   = true
  S.currentId = newId()
  const [wx, wy] = worldPt(e)

  if (['pen','marker','eraser'].includes(S.tool)) {
    S.pts = [[wx, wy]]
  } else {
    S.shapeStart = [wx, wy]
  }
}

function onMove(e) {
  if (!S.boardId) return
  const [wx, wy] = worldPt(e)

  // Broadcast cursor
  if (S.ws?.readyState === WebSocket.OPEN)
    S.ws.send(JSON.stringify({ type: 'cursor.move', x: wx, y: wy }))

  if (S.panning && S.panStart) {
    S.cam.x = S.panStart.cx + (e.clientX - S.panStart.mx)
    S.cam.y = S.panStart.cy + (e.clientY - S.panStart.my)
    renderBg(); renderAll(); drawSelectionOverlay(); return
  }

  if (S.tool === 'select' && S.selectDrag && S.selected.size) {
    const [wx, wy] = worldPt(e)
    const dx = wx - S.selectDrag.lastWx
    const dy = wy - S.selectDrag.lastWy
    S.selectDrag.lastWx = wx; S.selectDrag.lastWy = wy
    S.selectDrag.totalDx += dx; S.selectDrag.totalDy += dy
    for (const eid of S.selected) {
      const el = S.elements.get(eid); if (!el) continue
      const d = el.data
      if (d.points) d.points = d.points.map(([x, y]) => [x + dx, y + dy])
      else { d.x = (d.x || 0) + dx; d.y = (d.y || 0) + dy }
    }
    renderAll(); drawSelectionOverlay(); return
  }

  if (!S.drawing) return

  if (['pen','marker','eraser'].includes(S.tool)) {
    S.pts.push([wx, wy])
    clearOver()
    overCtx.save(); applyCam(overCtx)
    overCtx.globalAlpha = S.tool === 'marker' ? 0.35 : S.opacity
    drawStroke(overCtx, {
      points: S.pts,
      color: S.tool === 'eraser' ? '#ffffff' : S.color,
      width: S.tool === 'eraser' ? S.strokeWidth * 2.5 : S.strokeWidth,
    })
    overCtx.restore()
  } else if (['rect','ellipse','line','arrow'].includes(S.tool)) {
    const [sx, sy] = S.shapeStart
    clearOver()
    overCtx.save(); applyCam(overCtx)
    drawShape(overCtx, {
      kind: S.tool, x: sx, y: sy, w: wx - sx, h: wy - sy,
      color: S.color, style: { stroke: S.color, fill: S.fill, width: S.strokeWidth },
    })
    overCtx.restore()
  }
}

function onUp(e) {
  if (S.panning) {
    S.panning = false; S.panStart = null
    overCvs.style.cursor = S.spaceDown ? 'grab' : getCursor(); return
  }

  if (S.textTap) return   // the click that follows opens the text box

  if (S.tool === 'select') {
    if (S.selectDrag && S.selected.size) {
      const { totalDx, totalDy } = S.selectDrag
      if (Math.abs(totalDx) > 0.5 || Math.abs(totalDy) > 0.5) {
        const element_ids = [...S.selected]
        pushAction({ type: 'move', element_ids, dx: totalDx, dy: totalDy })
        postEvent({ type: 'element.move', payload: { element_ids, dx: totalDx, dy: totalDy } })
      }
    }
    S.selectDrag = null
    drawSelectionOverlay()
    return
  }

  if (!S.drawing) return
  S.drawing = false

  const [wx, wy] = worldPt(e)
  const eid = S.currentId; S.currentId = null
  if (!eid) return

  let ev = null

  if (['pen','marker','eraser'].includes(S.tool)) {
    if (S.pts.length === 1) S.pts.push([wx + 0.5, wy + 0.5])
    const isEraser = S.tool === 'eraser'
    const data = {
      points: S.pts,
      color: isEraser ? '#ffffff' : S.color,
      width: isEraser ? S.strokeWidth * 2.5 : S.strokeWidth,
      opacity: S.tool === 'marker' ? 0.35 : S.opacity,
      tool: S.tool,
    }
    addLocal(eid, 'stroke', S.elements.size, data)
    ev = { type: 'element.create', payload: { element_id: eid, type: 'stroke', z_index: S.elements.size - 1, data } }

  } else if (['rect','ellipse','line','arrow'].includes(S.tool)) {
    const [sx, sy] = S.shapeStart
    const w = wx - sx, h = wy - sy
    if (Math.abs(w) < 3 && Math.abs(h) < 3) { clearOver(); return }
    const data = {
      kind: S.tool, x: sx, y: sy, w, h,
      color: S.color, style: { stroke: S.color, fill: S.fill, width: S.strokeWidth },
    }
    addLocal(eid, 'shape', S.elements.size, data)
    ev = { type: 'element.create', payload: { element_id: eid, type: 'shape', z_index: S.elements.size - 1, data } }
  }

  clearOver()
  if (!ev) return

  renderAll()
  pushAction({ type: 'create', snapshot: snapshotEl(eid) })
  postEvent(ev)
}

function onWheel(e) {
  e.preventDefault()
  const r  = overCvs.getBoundingClientRect()
  const cx = e.clientX - r.left, cy = e.clientY - r.top
  const f  = e.deltaY < 0 ? 1.1 : 1 / 1.1
  doZoom(f, cx, cy)
}

// ─── Text tool ────────────────────────────────────────────────────────────────
function openTextInput(wx, wy) {
  const wrap  = $('text-wrap')
  const input = $('text-in')
  const [cx, cy] = cvsPt(wx, wy)
  wrap.style.left    = cx + 'px'
  wrap.style.top     = cy + 'px'
  wrap.style.display = 'block'
  // Below 16px, iOS zooms the whole page when the box gets focus
  input.style.fontSize = Math.max(matchMedia('(pointer: coarse)').matches ? 16 : 12, 18 * S.cam.scale) + 'px'
  input.style.color    = S.color
  input.value = ''
  input.focus()

  const eid = newId()

  function close() {
    input.onblur = input.onkeydown = null
    wrap.style.display = 'none'
    cvArea.scrollTo(0, 0); scrollTo(0, 0)   // undo any scrolling done to reveal the box
  }

  function commit() {
    close()
    const content = input.value.trim()
    if (!content) return
    const data = { x: wx, y: wy, content, size: 18, color: S.color, font: 'sans-serif' }
    addLocal(eid, 'text', S.elements.size, data)
    renderAll()
    pushAction({ type: 'create', snapshot: snapshotEl(eid) })
    postEvent({ type: 'element.create', payload: { element_id: eid, type: 'text', z_index: S.elements.size - 1, data } })
  }

  input.onblur = commit
  input.onkeydown = ev => {
    if (ev.key === 'Escape') close()
    if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); commit() }
    ev.stopPropagation()
  }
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
  const [cx, cy] = cvsPt(wx, wy)
  el.style.left = cx + 'px'; el.style.top = cy + 'px'
  clearTimeout(el._t)
  el._t = setTimeout(() => el.remove(), 6000)
}

// ─── Undo / Redo ──────────────────────────────────────────────────────────────
async function undo() {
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

// ─── Grouped changes (AI, fill) ───────────────────────────────────────────────────────────────
// A 'change' action holds [{ element_id, before, after }]; null means "not on the board".
function applyChanges(changes, side) {
  for (const c of changes) {
    const el = S.elements.get(c.element_id), to = c[side]
    if (!to) { if (el) el.deleted = true; S.selected.delete(c.element_id); continue }
    const now = new Date().toISOString()
    S.elements.set(c.element_id, {
      created_at: now, seq: null, ...el, updated_at: now,
      element_id: c.element_id, deleted: false, ...JSON.parse(JSON.stringify(to)),
    })
  }
  const sel = selectedLive().map(eid => S.elements.get(eid)).find(canFill)
  if (sel) showFill(getFill(sel))   // keep the Fill control in step, e.g. after undo
  renderAll(); drawSelectionOverlay()
}

async function commitChanges(changes, from, to) {
  applyChanges(changes, to)
  const evs = changes.map(c => {
    const { element_id } = c
    if (!c[to])   return { type: 'element.delete', payload: { element_id } }
    if (!c[from]) return { type: 'element.create', payload: { element_id, ...c[to] } }
    return { type: 'element.update', payload: { element_id, z_index: c[to].z_index, data: c[to].data } }
  })
  await postEvents(evs)
}

// ─── Chat ─────────────────────────────────────────────────────────────────────
// Conversations are kept per board in this browser: [{ role, text, ids?, failed? }]
const CHAT_ON = document.body.dataset.chat === 'on'   // set by the server from AI_ENABLED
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
    if (m.failed && i === chat.log.length - 1) el.append(makeBtn('Try again', retryMessage))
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
  } catch (e) {
    reply = { role: 'assistant', text: e.message, failed: true }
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

async function loadBoard(ref) {
  const load = ++loads
  $('home-err').textContent = ''
  try {
    // Fetch everything first, so the current board stays usable until the new one is ready
    const wb = await apiFetch('GET', `/whiteboards/${encodeURIComponent(ref)}`)
    await settleSaves(wb.id)
    const snap = await apiFetch('GET', `/whiteboards/${wb.id}/snapshot`)
    if (load !== loads) return

    $('text-in').blur()   // saves unfinished text to the board it was typed on
    cancelGesture()
    const switched = S.boardId !== wb.id
    S.boardId = wb.id; S.slug = wb.slug; S.owned = wb.owner_id === S.userId
    S.elements.clear(); S.undoStack = []; S.redoStack = []; S.selected.clear(); clearOver()
    $('cursors').replaceChildren()
    for (const el of snap.elements) S.elements.set(el.element_id, el)
    S.lastSeq = snap.seq
    if (switched) showDrawing()

    renderBg(); renderAll()
    chat.log = readChat(wb.id); renderChat()
    const url = '#' + encodeURIComponent(wb.slug)
    if (location.hash !== url) history[hashRef() === ref ? 'replaceState' : 'pushState'](null, '', url)
    setBoardTitle(wb.title)
    S.visibility = wb.visibility
    $('btn-share').hidden = !S.owned
    connectWS(wb.id)
    closeHome()
  } catch (e) {
    if (load !== loads) return
    if (S.boardId) history.replaceState(null, '', '#' + encodeURIComponent(S.slug))   // still on the old board
    openHome('Could not open: ' + e.message)
  }
}

// Start at the top left as usual, unless the drawing is somewhere else
function showDrawing() {
  S.cam = { x: 0, y: 0, scale: 1 }
  updateZoomLbl()
  const boxes = [...S.elements.values()].filter(el => !el.deleted).map(elBounds).filter(Boolean)
  const inView = b => b.x < cvArea.offsetWidth && b.y < cvArea.offsetHeight && b.x + b.w > 0 && b.y + b.h > 0
  if (boxes.length && !boxes.some(inView)) fitAll(1)
}

function leaveBoard(reason) {
  S.ws = null
  S.boardId = S.boardTitle = S.slug = null; S.owned = false
  S.elements.clear(); S.undoStack = []; S.redoStack = []; S.selected.clear()
  $('cursors').replaceChildren()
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
  input.value = title; input.maxLength = 200
  input.setAttribute('aria-label', 'Board name')
  let done = false
  const finish = (keep, refocus) => {
    if (done) return
    done = true
    const next = input.value.trim()
    input.replaceWith(label)
    if (refocus) label.focus()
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

// ─── Home screen: finding and creating boards ─────────────────────────────────
const home = { scope: 'mine', page: 1, loads: 0, timer: null }
const PREVIEW_SIDE = 480

function openHome(err = '') {
  $('home-err').textContent = err
  $('home-back').hidden = !S.boardId
  if (!$('home').hidden) return
  $('home').hidden = false
  document.body.classList.add('at-home')
  for (const id of ['sb', 'cv', 'chat']) $(id).inert = true
  $('home-search').value = ''; $('home-link').hidden = true
  if (!matchMedia('(pointer: coarse)').matches) $('home-search').focus()   // would open a phone's keyboard
  $('home-list').replaceChildren()
  loadHome()
}

function closeHome() {
  home.loads++
  $('home').hidden = true
  document.body.classList.remove('at-home')
  for (const id of ['sb', 'cv', 'chat']) $(id).inert = false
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

  const who = mine ? ACCESS_LABELS[wb.visibility] : 'By ' + (wb.owner_name || 'unknown')
  const meta = make('p', 'card-meta', `${timeAgo(wb.updated_at)} · ${who}`)
  const card = make('li', 'card')
  card.append(picture, row, meta)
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
const SHARE_HINTS = {
  'private':     'Only you can open this board.',
  'link-shared': 'Anyone with an account and the link can view and edit.',
  'public':      'Everyone with an account can find, view and edit this board.',
}

function showShare() {
  $('share-select').value = S.visibility
  $('share-hint').textContent = SHARE_HINTS[S.visibility]
  $('share-link').value = location.href
  $('share-row').hidden = S.visibility === 'private'
}

function initShare() {
  $('btn-share').addEventListener('click', () => {
    $('share-err').textContent = ''; $('share-copy').textContent = 'Copy link'
    showShare(); $('share').showModal()
  })
  $('share-select').addEventListener('change', async () => {
    const select = $('share-select')
    $('share-err').textContent = ''
    select.disabled = true
    try { S.visibility = (await apiFetch('PATCH', `/whiteboards/${S.boardId}`, { visibility: select.value })).visibility }
    catch (e) { $('share-err').textContent = 'Not changed: ' + e.message }
    select.disabled = false
    showShare()
  })
  $('share-copy').addEventListener('click', async () => {
    $('share-link').select()
    try { await navigator.clipboard.writeText($('share-link').value) }
    catch { document.execCommand('copy') }   // plain-http pages have no clipboard API
    $('share-copy').textContent = 'Copied'
  })
}

// ─── Fit to screen ────────────────────────────────────────────────────────────
function fitAll(maxScale = 4) {
  const els = [...S.elements.values()].filter(e => !e.deleted)
  if (!els.length) { S.cam = { x: 0, y: 0, scale: 1 }; renderBg(); renderAll(); updateZoomLbl(); return }

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const el of els) {
    const d = el.data
    if (d.points) for (const [x,y] of d.points) { minX=Math.min(minX,x); maxX=Math.max(maxX,x); minY=Math.min(minY,y); maxY=Math.max(maxY,y) }
    else if ('x' in d && 'w' in d) { minX=Math.min(minX,d.x); maxX=Math.max(maxX,d.x+(d.w||0)); minY=Math.min(minY,d.y); maxY=Math.max(maxY,d.y+(d.h||0)) }
    else if ('x' in d) { minX=Math.min(minX,d.x); maxX=Math.max(maxX,d.x+200); minY=Math.min(minY,d.y); maxY=Math.max(maxY,d.y+50) }
  }
  const pad = 80
  const cw = cvArea.offsetWidth, ch = cvArea.offsetHeight
  const ew = maxX - minX || 100, eh = maxY - minY || 100
  const scale = Math.min((cw - pad*2) / ew, (ch - pad*2) / eh, maxScale)
  const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2
  S.cam = { scale, x: cw / 2 - cx * scale, y: ch / 2 - cy * scale }
  renderBg(); renderAll(); updateZoomLbl()
}

// ─── Export as image ──────────────────────────────────────────────────────────
const EXPORT_PAD = 40, EXPORT_SCALE = 2
const EXPORT_MAX_SIDE = 8192, EXPORT_MAX_AREA = 16e6   // iOS cannot make larger canvases

// elBounds, widened to cover everything that is actually painted
function paintedBounds(ctx, el) {
  const b = elBounds(el), d = el.data
  if (!b) return null
  if (el.type === 'text') {
    const sz = d.size || 18
    setTextFont(ctx, d)
    b.w = Math.max(...(d.content || '').split('\n').map(line => ctx.measureText(line).width))
    b.h += sz * 0.3   // descenders on the last line
  } else if (d.kind === 'arrow') {
    const head = Math.max(10, (d.style?.width ?? d.width ?? 2) * 4) / 2
    b.x -= head; b.y -= head; b.w += head * 2; b.h += head * 2
  }
  return b
}

function renderExport() {
  const els = [...S.elements.values()].filter(el => !el.deleted).sort((a, b) => a.z_index - b.z_index)
  const cvs = document.createElement('canvas'), ctx = cvs.getContext('2d')
  const visible = els.filter(el => el.data.tool !== 'eraser')   // eraser marks are just white paint
  const boxes = (visible.length ? visible : els).map(el => paintedBounds(ctx, el)).filter(Boolean)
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
document.addEventListener('keydown', e => {
  if (e.target.closest?.('dialog')) return
  if (!$('home').hidden) {
    const clearing = e.target === $('home-search') && e.target.value   // Esc empties the search box first
    if (e.key === 'Escape' && S.boardId && !clearing) closeHome()
    return
  }
  const inCheckbox = e.target.type === 'checkbox' && (e.ctrlKey || e.metaKey)   // undo still works there
  if ((e.target.tagName === 'INPUT' && !inCheckbox) || e.target.tagName === 'TEXTAREA') return
  if (e.target.closest?.('#chat')) return   // it uses the keyboard itself
  if (e.key === ' ')        { e.preventDefault(); S.spaceDown = true; overCvs.style.cursor = 'grab'; return }
  if ((e.key === 'Delete' || e.key === 'Backspace') && S.tool === 'select' && S.selected.size) {
    e.preventDefault()
    deleteSelected()
    return
  }
  if (e.ctrlKey || e.metaKey) {
    if (e.key === 'z' && !e.shiftKey) { e.preventDefault(); undo() }
    if (e.key === 'z' &&  e.shiftKey) { e.preventDefault(); redo() }
    if (e.key === 'y')                { e.preventDefault(); redo() }
    if (e.key === 'a') {
      e.preventDefault()
      selectTool('select')
      for (const el of S.elements.values()) if (!el.deleted) S.selected.add(el.element_id)
      drawSelectionOverlay()
    }
    if (e.key === '=' || e.key === '+') { e.preventDefault(); const c = cvArea.offsetWidth/2, d = cvArea.offsetHeight/2; doZoom(1.2, c, d) }
    if (e.key === '-')       { e.preventDefault(); const c = cvArea.offsetWidth/2, d = cvArea.offsetHeight/2; doZoom(1/1.2, c, d) }
    if (e.key === '0')       { e.preventDefault(); fitAll() }
    return
  }
  const t = TOOL_KEYS[e.key.toLowerCase()]
  if (t) selectTool(t)
})
document.addEventListener('keyup', e => {
  if (e.key === ' ') { S.spaceDown = false; overCvs.style.cursor = getCursor() }
})

// ─── Tool selection ───────────────────────────────────────────────────────────
function selectTool(t) {
  if (t !== 'select') { S.selected.clear(); clearOver() }
  S.tool = t
  document.querySelectorAll('.tbtn[data-tool]').forEach(b => b.classList.toggle('active', b.dataset.tool === t))
  overCvs.style.cursor = getCursor()
}

function getCursor() {
  if (S.spaceDown || S.tool === 'pan')    return 'grab'
  if (S.tool === 'text')                  return 'text'
  if (S.tool === 'select')                return 'default'
  if (S.tool === 'eraser')                return 'cell'
  return 'crosshair'
}

// ─── UI helpers ───────────────────────────────────────────────────────────────
function setDot(state) {
  const d = $('conn-dot'); d.className = 'conn-dot ' + state
  d.title = state === 'online' ? 'Connected' : state === 'connecting' ? 'Connecting…' : 'Disconnected'
}

function setColor(c) {
  S.color = c
  $('color-custom').value = c
  document.querySelectorAll('.swatch').forEach(s => s.classList.toggle('active', s.dataset.c === c))
}

// Fill applies to new rectangles and ellipses, and to whatever is selected
function canFill(el) {
  return el.type === 'shape' ? ['rect', 'ellipse'].includes(el.data.kind)
       : el.type === 'stroke' && el.data.tool !== 'eraser'
}

function getFill(el) { return (el.type === 'shape' ? el.data.style?.fill : el.data.fill) || 'transparent' }

function showFill(fill) {
  S.fill = fill
  $('fill-on').checked = fill !== 'transparent'
  if (/^#[0-9a-f]{6}$/i.test(fill)) $('fill-color').value = fill
}

function setFill(fill) {
  showFill(fill)
  const state = el => ({ type: el.type, z_index: el.z_index, data: JSON.parse(JSON.stringify(el.data)) })
  const changes = selectedLive().map(eid => S.elements.get(eid))
    .filter(el => canFill(el) && getFill(el) !== fill)
    .map(el => {
      const before = state(el), after = state(el)
      if (el.type === 'shape') after.data.style = { ...after.data.style, fill }
      else after.data.fill = fill
      return { element_id: el.element_id, before, after }
    })
  if (!changes.length) return
  pushAction({ type: 'change', changes })
  commitChanges(changes, 'before', 'after')
}

// ─── Canvas resize ────────────────────────────────────────────────────────────
function resizeCvs() {
  const w = cvArea.offsetWidth, h = cvArea.offsetHeight
  for (const c of [bgCvs, mainCvs, overCvs]) { c.width = w; c.height = h }
  renderBg(); renderAll(); drawSelectionOverlay()
}
const ro = new ResizeObserver(resizeCvs)
ro.observe(cvArea)

// ─── Init ─────────────────────────────────────────────────────────────────────
async function init() {
  resizeCvs()

  // Build colour palette
  const pal = $('palette')
  for (const c of PALETTE_COLORS) {
    const sw = document.createElement('div')
    sw.className = 'swatch' + (c === S.color ? ' active' : '')
    sw.style.background = c; sw.dataset.c = c
    sw.addEventListener('click', () => setColor(c))
    pal.appendChild(sw)
  }

  // Tool buttons
  document.querySelectorAll('.tbtn[data-tool]').forEach(b => b.addEventListener('click', () => selectTool(b.dataset.tool)))

  // Props
  const ws = $('w-slider')
  ws.addEventListener('input', () => { S.strokeWidth = +ws.value; $('w-val').textContent = ws.value })
  const os = $('op-slider')
  os.addEventListener('input', () => { S.opacity = +os.value / 100; $('op-val').textContent = os.value + '%' })
  $('fill-on').addEventListener('change', e => setFill(e.target.checked ? $('fill-color').value : 'transparent'))
  $('fill-color').addEventListener('change', e => setFill(e.target.value))   // picking a colour turns fill on
  $('color-custom').addEventListener('input', e => setColor(e.target.value))

  // Zoom
  $('btn-zoom-in').addEventListener('click', () => doZoom(1.2, cvArea.offsetWidth/2, cvArea.offsetHeight/2))
  $('btn-zoom-out').addEventListener('click', () => doZoom(1/1.2, cvArea.offsetWidth/2, cvArea.offsetHeight/2))
  $('btn-fit').addEventListener('click', () => fitAll())
  $('btn-delete').addEventListener('click', deleteSelected)
  $('btn-undo').addEventListener('click', undo)
  $('btn-redo').addEventListener('click', redo)

  initChat()

  // Saving
  $('save-btn').addEventListener('click', () => {
    if (saves.queue.length) { sendSaves(); return }
    saves.lost = 0; showSaveState()
  })
  addEventListener('online', () => { if (saves.timer) sendSaves() })
  addEventListener('beforeunload', e => { if (saves.queue.length) e.preventDefault() })

  // Board mgmt
  $('btn-export').addEventListener('click', exportImage)
  initHome()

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
}

init()
