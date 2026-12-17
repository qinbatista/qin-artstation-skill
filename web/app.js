import { $, api, icon, notify } from './common.js'
import { mountGallery } from './gallery.js'
import * as splitter from './panels.js'

const splitView = $('#splitter')
for (const scope of [splitView, $('#screen').content]) {
  scope.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon) })
}
const gallery = mountGallery($('#gallery'), {
  api, notify, splitView, importPanel: splitter.upload,
  async split(id) {
    const panel = await api('fromimage/' + id, {})
    navigate('/panels#' + panel.id)
  },
})
const workspace = $('#workspace')

// Keep both workspaces mounted. Only the visible one receives imports and polls for changes.
const tabs = document.querySelectorAll('.destinations a')
const offsets = new Map()
let active, pollTimer, cycle = 0

async function poll(revealId) {
  const ticket = ++cycle
  clearTimeout(pollTimer)
  try {
    if (active === splitView) await splitter.refresh(revealId)
    else await gallery.refresh()
    $('#offline').hidden = true
  } catch (error) {
    if (ticket !== cycle) return
    if (active === splitView) notify(error.message)
    else $('#offline').hidden = false
  } finally {
    if (ticket === cycle && !document.hidden) pollTimer = setTimeout(poll, active === splitView ? splitter.pollDelay() : 3000)
  }
}

function showWorkspace() {
  const split = location.pathname === '/panels'
  const next = split ? splitView : workspace
  if (next !== active) {
    if (active) offsets.set(active, window.scrollY)
    active = next
    gallery.reset()
    workspace.hidden = split
    splitView.hidden = !split
    for (const tab of tabs) {
      if (tab.pathname === location.pathname) {
        tab.setAttribute('aria-current', 'page')
        document.title = tab.textContent + ' · Qin Artstation'
      } else tab.removeAttribute('aria-current')
    }
    window.scrollTo(0, offsets.get(active) || 0)
  }
  if (!split && location.hash) gallery.followLink()
  poll(location.hash.slice(1))
}

function navigate(path) {
  history.pushState(null, '', path)
  showWorkspace()
}
for (const tab of tabs) {
  tab.onclick = event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (tab.pathname !== location.pathname) navigate(tab.pathname)
  }
}
history.scrollRestoration = 'manual'
window.addEventListener('popstate', showWorkspace)
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(pollTimer)
  else poll()
})
showWorkspace()
