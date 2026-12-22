// Only the hosted authority commits revisions. Credentials and drafts live in this tab.
const $ = id => document.getElementById(id)
const status = message => { $('status').textContent = message }
const pretty = data => JSON.stringify(data, null, 2)
const encode = bytes => btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
const random = () => encode(crypto.getRandomValues(new Uint8Array(32)))
const digest = async data => new Uint8Array(await crypto.subtle.digest('SHA-256', data))
let token, subject, login, current, dirty, requestId, conflictHead, reviewed, busy, generation = 0

function report(error) {
  status(error instanceof TypeError ? 'Connection lost. Keep this tab open and refresh to reconnect.' : error.message)
}

function action(fn) {
  return async () => {
    if (busy) return
    busy = true
    generation++
    $('workspace').inert = true
    try { await fn() } catch (error) { report(error) } finally {
      busy = false
      $('workspace').inert = false
    }
  }
}

async function api(path, options = {}, bearer = token) {
  const response = await fetch(path, {...options, redirect: 'error', credentials: 'omit',
    headers: {...options.headers, Authorization: `Bearer ${bearer}`}})
  if (response.status === 401) {
    if (bearer === token) token = null
    throw Error('Session expired. Sign in again in this tab to keep your draft.')
  }
  if (response.status === 409) {
    const result = await response.json()
    conflictHead = result.current_revision_id
    $('changes').textContent = `Current revision: ${conflictHead}\nCurrent → draft:\n${pretty(result.changes)}`
    $('rebase').hidden = false
    throw Error('The project changed. Your draft is intact. Review the differences below before retrying.')
  }
  if (!response.ok) {
    if ([403, 404].includes(response.status)) throw Error('Access denied or removed. No changes saved.')
    throw Error(`Request failed (${response.status}). Check the project data and permissions.`)
  }
  return response.headers.get('Content-Type') === 'application/zip' ? response.blob() : response.json()
}

const path = () => '/projects/' + current.project_id
const revision = () => path() + '/revisions/' + current.revision_id
const post = (url, data) => api(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify(data)})

if (location.pathname === '/callback') {
  const query = new URLSearchParams(location.search)
  history.replaceState(null, '', '/callback')
  window.opener?.postMessage({code: query.get('code'), state: query.get('state')}, location.origin)
  window.close()
}

$('login').onclick = action(async () => {
  const popup = window.open('about:blank', '_blank', 'popup,width=540,height=720')
  if (!popup) throw Error('Allow this site to open a sign-in window.')
  const config = await (await fetch('/oauth/config')).json()
  if (new URL(config.redirect_uri).origin !== location.origin) throw Error('Wrong sign-in origin.')
  const verifier = random(), state = random()
  const challenge = encode(await digest(new TextEncoder().encode(verifier)))
  const url = new URL(config.authorize_url)
  const {client_id, redirect_uri, scope, audience} = config
  url.search = new URLSearchParams({response_type: 'code', client_id, redirect_uri, audience, scope,
    code_challenge_method: 'S256', code_challenge: challenge, state})
  login = {popup, state, verifier, config}
  popup.location.replace(url)
})

window.addEventListener('message', event => {
  if (!login || event.origin !== location.origin || event.source !== login.popup || event.data?.state !== login.state) return
  const {config, verifier} = login
  login = null
  action(async () => {
    if (!event.data.code) throw Error('Sign-in canceled.')
    const response = await fetch(config.token_url, {method: 'POST', redirect: 'error', credentials: 'omit',
      body: new URLSearchParams({grant_type: 'authorization_code', code: event.data.code,
        code_verifier: verifier, client_id: config.client_id, redirect_uri: config.redirect_uri})})
    if (!response.ok) throw Error('Sign-in failed.')
    const newToken = (await response.json()).access_token
    if (!newToken) throw Error('Provider returned no access token.')
    const me = await api('/me', {}, newToken)
    if (subject && subject !== me.subject) {
      throw Error('Sign back in as the original user or sign out to discard this session.')
    }
    token = newToken
    subject = me.subject
    $('identity').textContent = `Subject: ${subject}`
    $('publishPanel').hidden = !me.scopes.includes('share')
    $('logout').hidden = $('workspace').hidden = false
    await refresh()
  })()
})
$('logout').onclick = () => { if (!dirty || confirm('Discard the unsaved draft and sign out?')) location.reload() }

function options(id, values, selected) {
  $(id).replaceChildren(...values.map(value => new Option(value, value, false, value === selected)))
}

async function load(project, rid = null, background = false) {
  const version = generation
  const url = '/projects/' + project
  const record = await api(url + (rid ? '/revisions/' + rid : ''))
  const can = permission => record.permissions.includes(permission)
  const history = await api(url + '/history')
  const grants = can('share') ? await api(url + '/grants') : []
  if (generation !== version || (background && dirty)) return
  if (current?.project_id !== project) resetGrant()
  current = record
  current.following = !rid && !record.pinned
  options('history', history, record.revision_id)
  $('document').hidden = false
  $('mode').textContent = record.pinned ? 'Pinned revision' : rid ? 'History' : 'Following latest'
  $('head').hidden = record.pinned || !rid
  $('assets').textContent = 'Assets: ' + (Object.keys(record.assets).join(', ') || 'none')
  $('design').value = pretty(record.design)
  $('design').readOnly = !can('edit') || record.read_only || record.typed_edits || !current.following
  $('fork').hidden = !can('fork')
  $('export').hidden = !can('export')
  $('sharing').hidden = !can('share')
  $('grants').replaceChildren(...grants.map(grant => {
    const row = document.createElement('p'), revoke = document.createElement('button')
    revoke.textContent = 'Revoke'
    revoke.onclick = action(async () => {
      await api(url + '/grants?subject=' + encodeURIComponent(grant.subject), {method: 'DELETE'})
      row.remove()
    })
    row.append(`${grant.subject} • ${grant.revision_id || 'all revisions'} ${['edit', 'export', 'fork'].filter(k => grant[k]).join(', ')} `, revoke)
    return row
  }))
  draft(false)
  status(record.typed_edits ? 'Native design. Use validated edits, not raw JSON.' :
    $('design').readOnly ? 'Read only. Changes require edit access and a supported generator.' : 'Up to date.')
}

async function refresh(preferred) {
  const projects = await api('/projects')
  const link = new URLSearchParams(location.hash.slice(1))
  const linked = !current && !preferred && link.get('project')
  const pid = preferred || current?.project_id || linked || projects[0]
  options('projects', projects, pid)
  if (dirty) {
    const latest = await api(path())
    status(latest.revision_id === current.revision_id ? 'Draft retained.' : 'Newer revision available. Save to compare.')
  } else if (pid && projects.includes(pid)) {
    const revision = linked ? link.get('revision') : null
    if (revision && !/^[a-f0-9]{64}$/.test(revision)) throw Error('Invalid revision link.')
    await load(pid, revision)
  } else {
    $('document').hidden = true
    current = null
    status(linked ? 'Linked project unavailable. Check your access.' : 'Select a project or publish a reviewed file.')
  }
}

function draft(changed) {
  dirty = changed
  requestId = crypto.randomUUID()
  $('changes').textContent = ''
  $('rebase').hidden = true
  for (const id of ['save', 'discard']) $(id).disabled = !dirty
  for (const id of ['projects', 'history', 'fork', 'grant', 'file']) $(id).disabled = dirty
  $('publish').disabled = dirty || !reviewed
  if (dirty) status('Unsaved draft. Keep this tab open until saved.')
}

$('projects').onchange = action(() => load($('projects').value))
$('history').onchange = action(() => load(current.project_id, $('history').value))
$('head').onclick = $('refresh').onclick = action(() => refresh())
$('design').oninput = () => draft(true)
$('discard').onclick = action(() => load(current.project_id))
$('save').onclick = action(async () => {
  await post(path() + '/save', {design: JSON.parse($('design').value),
    expected_base: current.revision_id, request_id: requestId})
  await load(current.project_id)
})
$('rebase').onclick = () => {
  current.revision_id = conflictHead
  draft(true)
  status(`Draft now based on ${conflictHead}. Review and save to replace the current design.`)
}
$('fork').onclick = action(async () => refresh((await post(revision() + '/fork')).project_id))
$('export').onclick = action(async () => {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await api(revision() + '/export'))
  link.download = `panda-${current.revision_id}.zip`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
})

function resetGrant() {
  $('subject').value = ''
  for (const id of ['edit', 'follow', 'allowExport', 'allowFork']) $(id).checked = false
  $('edit').disabled = true
}

$('follow').onchange = () => {
  $('edit').disabled = !$('follow').checked
  $('edit').checked = false
}
$('grant').onclick = action(async () => {
  const grant = {subject: $('subject').value.trim(), revision_id: $('follow').checked ? null : current.revision_id,
    edit: $('edit').checked, export: $('allowExport').checked, fork: $('allowFork').checked}
  if (!grant.subject) throw Error('Enter the recipient’s exact provider subject.')
  if (!confirm(`Grant access to ${grant.subject} for ${grant.revision_id || 'ALL past and future revisions'} and assets?\n${pretty(grant)}`)) return
  await post(path() + '/grants', grant)
  resetGrant()
  await load(current.project_id, current.following ? null : current.revision_id)
})
$('revoke').onclick = action(async () => {
  if (!confirm('Remove every recipient from this project?')) return
  await api(path() + '/grants', {method: 'DELETE'})
  $('grants').replaceChildren()
})

$('file').onchange = action(async () => {
  reviewed = null
  $('publish').disabled = true
  $('review').textContent = ''
  const file = $('file').files[0]
  if (!file) return
  if (file.size > 256 * 1024 * 1024) throw Error('File exceeds the Panda bundle limit.')
  const bytes = await file.arrayBuffer(), decoder = new TextDecoder('utf-8', {fatal: true})
  const zip = file.name.toLowerCase().endsWith('.zip')
  let manifest = bytes
  if (zip) {
    // ProjectStore writes an uncompressed manifest as the first ZIP entry.
    const view = new DataView(bytes)
    const end = 30 + view.getUint16(26, true)
    const start = end + view.getUint16(28, true)
    if (view.getUint32(0, true) !== 0x04034b50 || view.getUint16(8, true) !== 0 ||
        decoder.decode(bytes.slice(30, end)) !== 'manifest.json') throw Error('Select a Panda project ZIP.')
    manifest = bytes.slice(start, start + view.getUint32(18, true))
  }
  const preview = decoder.decode(manifest)
  JSON.parse(preview)
  const sha = Array.from(await digest(bytes), b => b.toString(16).padStart(2, '0')).join('')
  $('review').textContent = `${file.name} • ${file.size} bytes • SHA-256 ${sha}\n${preview}`
  reviewed = {bytes, sha, type: zip ? 'application/zip' : 'application/json'}
  $('publish').disabled = false
})
$('publish').onclick = action(async () => {
  const created = await api('/projects', {method: 'POST', body: reviewed.bytes,
    headers: {'Content-Type': reviewed.type, 'X-Reviewed-SHA256': reviewed.sha}})
  reviewed = null
  $('publish').disabled = true
  $('review').textContent = $('file').value = ''
  $('publishPanel').open = false
  await refresh(created.project_id)
})

async function poll() {
  if (!busy && token && !dirty && current?.following && !document.hidden) {
    try { await load(current.project_id, null, true) } catch (error) { report(error) }
  }
  setTimeout(poll, 5000)
}
poll()
