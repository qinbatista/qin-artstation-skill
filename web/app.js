const $ = selector => document.querySelector(selector)
const modal = $('#modal')
const glyphs = {
  plus: 'M12 5v14M5 12h14',
  folder: 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M9 9a3 3 0 1 1 5 2.3q-2 1.2-2 2.7M12 17h.01',
  copy: 'M9 9h12v12H9zM5 15H3V3h12v2',
  close: 'M6 6l12 12M18 6 6 18',
  edit: 'M4 20l5-1L21 7l-4-4L5 15zM14 6l4 4',
  history: 'M3 4v5h5M3.4 9A9 9 0 1 1 4 16M12 7v5l3 2',
  split: 'M3 3h7v7H3zm11 0h7v7h-7zM3 14h7v7H3zm11 0h7v7h-7z',
  chevron: 'M6 9l6 6 6-6',
  more: 'M5 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M12 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M19 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2',
  eye: 'M2 12q10-16 20 0-10 16-20 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  image: 'M11 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-6M3 17l5-5 4 4 4-4 4 4M9 8a1 1 0 1 1-2 0 1 1 0 1 1 2 0M18 2v8m-4-4h8',
  text: 'M4 8V5h16v3M12 5v14m-4 0h8',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  review: 'M3 4h18v13H9l-5 4v-4H3zM7 10l3 3 6-6',
}
function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${glyphs[name]}"/></svg>`
}
for (const scope of [document, $('#collection').content]) {
  scope.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon) })
}
const esc = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;")
const panels = new Map()
let settings, serial = 0, toastTimer
const engines = {agent:'Codex', pattern:'本地纹样', local:'本机模型'}

function notify(text) {
  clearTimeout(toastTimer)
  $('#toast').textContent = text
  $('#toast').hidden = false
  if (modal.open) modal.append($('#toast'))
  toastTimer = setTimeout(() => { $('#toast').hidden = true }, 3300)
}
function guard(fn) {
  return async event => {
    const button = event?.target?.closest?.('button') || event?.submitter
    if (button) button.disabled = true
    try { await fn(event) }
    catch (error) { notify(error.message) }
    finally { if (button) button.disabled = false }
  }
}

async function api(action, body) {
  const options = body === undefined ? {} : {
    method:'POST', headers:{'X-Studio':'1','Content-Type':body instanceof File ? 'application/octet-stream':'application/json'},
    body:body instanceof File ? body : JSON.stringify(body)
  }
  const response = await fetch('/api/' + action, options)
  const result = await response.json()
  if (!response.ok) throw new Error(result.error || '操作失败')
  return result
}

function popup(title, content, kind='') {
  document.body.append($('#toast'))
  modal.className = kind
  modal.innerHTML = `<div class="line dialogTitle"><h2 id="modalTitle">${esc(title)}</h2><button aria-label="关闭" class="plain square close">${icon('close')}</button></div>${content}`
  $('.close').onclick = () => modal.close()
  if (!modal.open) modal.showModal()
}
modal.onclose = () => { document.body.append($('#toast')); modal.innerHTML = '' }

async function copy(text) {
  await navigator.clipboard.writeText(text)
  notify('已复制')
}
function handoff(text, title) {
  popup(title, `<p>复制到本项目的 Codex 对话中执行。</p>
    <details><summary>查看指令</summary><textarea aria-label="指令" readonly id="command" rows="5">${esc(text)}</textarea></details>
    <footer><button id="copy" class="primary">${icon('copy')}复制指令</button></footer>`)
  $('#copy').onclick = guard(() => copy(text))
}
function libraryHint() {
  return settings.cacheOverride ? `本次使用独立资料库，所有 station.py 命令请在子命令前加 --cache，路径为 ${JSON.stringify(settings.cacheOverride)}。` : ''
}
function editor(current, prompt=false) {
  const title = prompt ? '画风提示词' : current ? '重命名' : '新建画风集合'
  const field = prompt
    ? `<textarea autofocus name="notes" aria-label="画风提示词" rows="6" maxlength="2000" placeholder="每次用这个画风 ID 生图时沿用">${esc(current.notes)}</textarea>`
    : `<input required autofocus name="name" aria-label="集合名称" placeholder="集合名称" autocomplete="off" value="${esc(current?.name || '')}">`
  popup(title, `<form id="editor">${field}<footer><button class="primary">${current ? '保存' : '创建'}</button></footer></form>`)
  if (current && !prompt) $('#editor input').select()
  $('#editor').onsubmit = guard(async event => {
    event.preventDefault()
    const body = Object.fromEntries(new FormData(event.target))
    if (current) body.revision = current.revision
    const result = await api(current ? 'update/' + current.id : 'create', body)
    modal.close()
    await refresh()
    if (!current) panels.get(result.id)?.reveal()
  })
}

function setupMenu(button, menu) {
  button.setAttribute('popovertarget', menu.id)
  menu.onbeforetoggle = event => {
    if (event.newState !== 'open') return
    const rect = button.getBoundingClientRect()
    const below = innerHeight - rect.bottom
    const up = below < 248 && rect.top > below
    menu.style.right = Math.max(8, innerWidth - Math.max(202, rect.right)) + 'px'
    menu.style.top = up ? 'auto' : rect.bottom + 4 + 'px'
    menu.style.bottom = up ? innerHeight - rect.top + 4 + 'px' : 'auto'
    menu.style.maxHeight = Math.max(0, (up ? rect.top : below) - 12) + 'px'
  }
  menu.onclick = event => {
    if (event.target.closest('button')) menu.hidePopover()
  }
}

function galleryShape(images) {
  if (!images.length) return ''
  if (images.every(i => i.width >= i.height * 1.55)) return 'wide'
  if (images.every(i => i.width < i.height * .81)) return 'tall'
  return ''
}
function card(item) {
  const disabled = !item.active ? '<small class="badge">已停用</small>' : ''
  if (!item.available) return `<div class="missing">文件已清理<small>${esc(item.name)}</small></div>`
  return `<div class="card">
    <button class="thumb" style="--ratio:${item.width}/${item.height}" data-view="${item.id}" title="${esc(item.name)}" aria-label="预览 ${esc(item.name)}">
    <img alt="${esc(item.name)}" src="/api/thumb/${item.id}" loading="lazy">${disabled}</button>
    <button data-split="${item.id}" class="square" title="拆图" aria-label="拆图 ${esc(item.name)}">${icon('split')}</button></div>`
}
function syncArrows(row) {
  const end = row.scrollWidth - row.clientWidth
  const overflow = row.childElementCount > 1 && end > 1
  row.previousElementSibling.hidden = !overflow || row.scrollLeft < 1
  row.nextElementSibling.hidden = !overflow || end - row.scrollLeft < 1
  row.tabIndex = overflow ? 0 : -1
}
const stripSizes = new ResizeObserver(entries => {
  for (const {target} of entries) syncArrows(target)
})
function setupStrip(row) {
  row.classList.add('rail')
  function arrow(direction, label) {
    const button = document.createElement('button')
    button.className = 'square step ' + (direction < 0 ? 'back' : 'next')
    button.hidden = true
    button.setAttribute('aria-label', label)
    button.innerHTML = icon('chevron')
    button.onclick = event => {
      event.stopPropagation()
      const step = row.children[1].offsetLeft - row.children[0].offsetLeft
      row.scrollBy({left:direction * step * Math.max(1, Math.floor(row.clientWidth / step))})
    }
    return button
  }
  row.before(arrow(-1, '向左滚动'))
  row.after(arrow(1, '向右滚动'))
  row.onscroll = () => syncArrows(row)
  stripSizes.observe(row)
}
function renderStrip(row, images, empty='') {
  const shape = galleryShape(images)
  row.classList.toggle('wide', shape === 'wide')
  row.classList.toggle('tall', shape === 'tall')
  row.innerHTML = images.length ? images.map(card).join('') : empty
  syncArrows(row)
}
function createPanel(id) {
  const root = $('#collection').content.firstElementChild.cloneNode(true)
  const find = selector => root.querySelector(selector)
  const fold = find('.fold')
  const body = find('.body')
  const menu = find('.menu')
  const sources = find('.sources')
  const records = find('.records')
  const results = find('.results')
  const key = 'artstation.fold.' + id + '.refs'
  let style, showDisabled = false, historyRequest = 0

  root.dataset.style = id
  root.tabIndex = -1
  find('.name').id = 'name-' + id
  root.setAttribute('aria-labelledby', 'name-' + id)
  body.id = 'body-' + id
  fold.setAttribute('aria-controls', body.id)
  menu.id = 'actions-' + id
  setupMenu(find('.options'), menu)
  setupStrip(sources)
  setupStrip(results)
  find('.copyStyle span').textContent = 'ID ' + id
  find('.copyStyle').onclick = guard(() => copy(id))
  find('.upload').onclick = () => choose(id)
  find('.rename').onclick = () => editor(style)
  find('.prompt').onclick = () => editor(style, true)
  find('.review').onclick = () => handoff(`请按 skills/artstation/SKILL.md 审查画风集合 ${id}。${libraryHint()}查看实际参考图和生成图，给出具体差异和改进建议，记录审查意见。修改画风或替换参考图前先让我确认。`, 'AI 审查画风')
  find('.history').onclick = guard(async () => {
    const current = await api('style/' + id)
    popup('审查记录', current.reviews.map(r => `<p class="notes">v${r.revision}　${esc(r.comment)}</p>`).join(''))
  })
  find('.disabledRefs').onclick = () => {
    showDisabled = !showDisabled
    setExpanded(true)
    renderSources()
  }

  function setExpanded(expanded) {
    fold.setAttribute('aria-expanded', expanded)
    body.hidden = !expanded
    if (!expanded) records.open = false
    try { sessionStorage.setItem(key, expanded ? 'open' : 'closed') }
    catch { /* Storage can be unavailable in private browsing. */ }
  }
  try { setExpanded(sessionStorage.getItem(key) !== 'closed') }
  catch { setExpanded(true) }
  fold.onclick = () => setExpanded(body.hidden)

  function renderSources() {
    const refs = style.references
    const selected = showDisabled ? refs : refs.filter(i => i.active)
    find('.disabledRefs').hidden = refs.every(i => i.active)
    find('.disabledRefs span:last-child').textContent = showDisabled ? '隐藏停用' : '查看停用'
    find('.upload').hidden = !selected.length
    renderStrip(sources, selected,
      `<button class="dropbox" title="PNG、JPG、WebP · 最大 32 MB">${icon('plus')}添加参考图</button>`)
  }

  const renderHistory = guard(async () => {
    const request = ++historyRequest
    if (!records.open) return renderStrip(results, [])
    const current = await api('style/' + id)
    if (!records.open || request !== historyRequest) return
    const outputs = current.images.filter(i => i.kind === 'generated').reverse()
    renderStrip(results, outputs)
  })
  records.ontoggle = renderHistory
  body.onclick = guard(async event => {
    const button = event.target.closest('button')
    if (!button) return
    if (button.classList.contains('dropbox')) return choose(id)
    const data = button.dataset
    if (data.split) return split(data.split)
    if (data.view) {
      const current = await api('style/' + id)
      view(current, current.images.find(i => i.id === data.view))
    }
  })

  function update(next) {
    const previous = style
    style = next
    if (previous?.name !== style.name) find('.name').textContent = style.name
    find('.history').hidden = !style.reviewed
    if (JSON.stringify(previous?.references) !== JSON.stringify(style.references)) renderSources()
    records.hidden = !style.latest
    if (records.open && previous?.latest !== style.latest) renderHistory()
  }
  function reveal() {
    setExpanded(true)
    root.scrollIntoView({block:'nearest'})
    root.focus({preventScroll:true})
  }
  function remove() {
    stripSizes.unobserve(sources)
    stripSizes.unobserve(results)
    root.remove()
  }
  $('#collections').append(root)
  return {remove, update, reveal}
}

function followLink() {
  panels.get(location.hash.slice(1))?.reveal()
}
async function refresh() {
  const ticket = ++serial
  const data = await api('gallery')
  if (ticket !== serial) return
  const first = !settings
  settings = data
  const ids = new Set(data.styles.map(s => s.id))
  for (const [id, panel] of panels) {
    if (ids.has(id)) continue
    panel.remove()
    panels.delete(id)
  }
  for (const style of data.styles) {
    if (!panels.has(style.id)) panels.set(style.id, createPanel(style.id))
    panels.get(style.id).update(style)
  }
  $('#workspace').hidden = false
  if (first) followLink()
}

async function upload(id, files) {
  const list = Array.from(files)
  if (!list.length) return
  let added = 0, duplicates = 0
  const errors = []
  for (const file of list) {
    notify('正在导入 ' + file.name)
    try {
      const saved = await api('upload/' + id + '?name=' + encodeURIComponent(file.name), file)
      if (saved.duplicate) duplicates++
      else added++
    } catch (error) { errors.push(file.name + ' ' + error.message) }
  }
  await refresh()
  if (added) panels.get(id)?.reveal()
  const text = '已导入 ' + added + ' 张' + (duplicates ? '，跳过 ' + duplicates + ' 张重复图' : '')
  if (errors.length) popup(text, '<p>' + errors.map(esc).join('<br>') + '</p>')
  else notify(text)
}
function choose(id) {
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = 'image/png,image/jpeg,image/webp'
  input.multiple = true
  input.onchange = guard(() => upload(id, input.files))
  input.click()
}

function view(current, item) {
  const generated = item.kind === 'generated'
  const job = current.jobs.find(j => j.result === item.id)
  const history = current.splits.filter(s => s.image === item.id)
  popup(generated ? '生成图' : '参考图', `
    <div class="viewer"><img src="/api/file/${item.id}" alt="${esc(item.name)}"></div>
    <div class="line fileinfo"><strong>${esc(item.name)}</strong><small>${item.width} × ${item.height} · ${item.ext.toUpperCase()}</small></div>
    ${job ? `<details><summary>提示词 · ${engines[job.engine]}</summary><p>${esc(job.prompt)}</p></details>` : ''}
    ${history.length ? '<details><summary>拆图记录 · ' + history.length + '</summary>' + history.map(s =>
      `<a href="/api/zip/${s.id}" download>${icon('download')}${s.total} 块 · ${new Date(s.created*1000).toLocaleString()}</a>`).join('') + '</details>' : ''}
    <footer>${job?.edit ? '<button id="replace">替换原参考图</button>' : ''}<button id="use">${generated ? '设为参考图' : item.active ? '停用参考图' : '重新启用'}</button>
    <a href="/api/file/${item.id}" download="${item.id}.${item.ext}">${icon('download')}原图</a>
    <button class="primary" id="slice">${icon('split')}拆图</button></footer>`, 'large')
  $('#slice').onclick = guard(() => split(item.id))
  if ($('#replace')) $('#replace').onclick = guard(async () => {
    await api('promote/' + item.id, {replace:true})
    modal.close()
    await refresh()
    notify('已替换，旧图可在停用列表中恢复')
  })
  $('#use').onclick = guard(async () => {
    let label
    if (generated) {
      const result = await api('promote/' + item.id, {})
      label = result.duplicate ? '参考库中已有这张图片' : '已保存到长期参考库'
    } else {
      await api('update/' + current.id, {revision:current.revision,[item.active ? 'disable':'enable']:[item.id]})
      label = item.active ? '已停用，原图仍保留' : '已启用'
    }
    modal.close()
    await refresh()
    notify(label)
  })
}
async function split(id) {
  const panel = await api('fromimage/' + id, {})
  location.href = '/panels#' + panel.id
}

setupMenu($('[popovertarget="tools"]'), $('#tools'))
$('#create').onclick = () => editor()
$('#storage').onclick = () => {
  if (!settings) return
  const labels = {reference:'长期参考图',generated:'临时生成图',splits:'临时组件与导出包',panels:'UI 原图'}
  popup('存储位置', Object.entries(settings.paths).map(([key, path]) => `<label>${labels[key]}<code>${esc(path)}</code></label>`).join('') +
    '<p>迁移前备份并复制原文件，修改 artstation.local.json 后重启。</p>')
}
$('#help').onclick = () => popup('使用指南', `
  <p>点底部的＋新建集合。把参考图拖入集合，或点选集合后粘贴。复制画风 ID，发给 Codex 生图。</p>
  <p>生成图可点「设为参考图」长期保存。</p>
  <p>打开图片，点「拆图」进入 UI 工作台。</p>`)

function panelAt(event) {
  if (modal.open) return
  const root = event.target.closest?.('.panel')
  if (root) return root
  if (panels.size === 1) return $('.panel')
}
function clearDrop() {
  $('.panel.dragging')?.classList.remove('dragging')
}
window.addEventListener('dragover', event => {
  event.preventDefault()
  if (!event.dataTransfer.types.includes('Files')) return
  const target = panelAt(event)
  if (target !== $('.panel.dragging')) {
    clearDrop()
    target?.classList.add('dragging')
  }
})
window.addEventListener('dragleave', event => { if (!event.relatedTarget) clearDrop() })
function importFiles(event, files) {
  if (modal.open || !files.length) return
  event.preventDefault()
  const target = panelAt(event)
  if (!target) return notify(panels.size ? '请先选中要添加图片的集合' : '请先新建画风集合')
  return upload(target.dataset.style, files)
}
window.addEventListener('drop', guard(event => {
  event.preventDefault()
  clearDrop()
  return importFiles(event, event.dataTransfer.files)
}))
window.addEventListener('paste', guard(event => importFiles(event, event.clipboardData.files)))
window.addEventListener('hashchange', followLink)
async function poll() {
  try {
    await refresh()
    $('#offline').hidden = true
  } catch {
    $('#offline').hidden = false
  } finally { setTimeout(poll, 3000) }
}
poll()
