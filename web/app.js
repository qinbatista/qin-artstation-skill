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
  layers: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  review: 'M3 4h18v13H9l-5 4v-4H3zM7 10l3 3 6-6',
}
function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${glyphs[name]}"/></svg>`
}
document.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon) })
const esc = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;")
let settings, style, serial = 0, toastTimer
let showDisabled = false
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
function editor(current) {
  popup(current ? '重命名图集' : '新建图集', `<form id="editor">
    <input required autofocus name="name" aria-label="图集名称" placeholder="图集名称" autocomplete="off" value="${esc(current?.name || '')}">
    <footer><button class="primary">${current ? '保存' : '创建'}</button></footer></form>`)
  if (current) $('#editor input').select()
  $('#editor').onsubmit = guard(async event => {
    event.preventDefault()
    const body = Object.fromEntries(new FormData(event.target))
    if (current) body.revision = current.revision
    const result = await api(current ? 'update/' + current.id : 'create', body)
    modal.close()
    select(result.id)
  })
}
function select(id) {
  if (location.hash === '#' + id) return guard(() => refresh(true))()
  location.hash = id
}
function revealAlbum() {
  $('#styles [aria-current]')?.scrollIntoView({block:'nearest', inline:'nearest', container:'nearest'})
}
function albumIcon(ids) {
  const tiles = ids.map(id => `<img src="/api/thumb/${id}" loading="lazy" alt="">`).join('')
  return `<span class="albumIcon" aria-hidden="true">${tiles || icon('layers')}</span>`
}
// Keep long controls intact when a square tile would hide most of the image.
$('#styles').addEventListener('load', ({target}) => {
  if (!target.matches('.albumIcon img')) return
  const ratio = target.naturalWidth / target.naturalHeight
  if (ratio > 2 || ratio < .5) target.classList.add('fit')
}, true)
$('#styles').addEventListener('error', ({target}) => {
  if (!target.matches('.albumIcon img')) return
  const tile = target.parentElement
  target.remove()
  if (!tile.childElementCount) tile.innerHTML = icon('layers')
}, true)
// The album list changes its scroll axis when it moves above the gallery.
new ResizeObserver(revealAlbum).observe($('#styles'))

// Keep the sidebar preference separate from each album's two sections.
const folds = document.querySelectorAll('.fold')
function setExpanded(button, expanded) {
  const target = button.getAttribute('aria-controls')
  button.setAttribute('aria-expanded', expanded)
  $('#' + target).hidden = !expanded
  if (target === 'styles') button.title = expanded ? '收起图集' : '展开图集'
}
function foldKey(button) {
  const target = button.getAttribute('aria-controls')
  return 'artstation.fold.' + (target === 'styles' ? target : style.id + '.' + target)
}
for (const button of folds) {
  button.onclick = () => {
    const expanded = button.getAttribute('aria-expanded') !== 'true'
    setExpanded(button, expanded)
    try { sessionStorage.setItem(foldKey(button), expanded ? 'open' : 'closed') }
    catch { /* Storage may be unavailable in private browsing. */ }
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
function render() {
  const refs = style.images.filter(i => i.kind === 'reference')
  const enabled = refs.filter(i => i.active)
  const selected = showDisabled ? refs : enabled
  const outputs = style.images.filter(i => i.kind === 'generated').reverse()
  $('#styleName').textContent = style.name
  $('#copyStyle span').textContent = 'ID ' + style.id
  $('#history').hidden = !style.reviews.length
  $('#disabledRefs').hidden = refs.length === enabled.length
  $('#disabledRefs span:last-child').textContent = showDisabled ? '隐藏停用' : '查看停用'
  $('#upload').hidden = !selected.length
  $('#refs').className = 'grid sources ' + galleryShape(selected)
  $('#refs').innerHTML = selected.length ? selected.map(card).join('') :
    `<button class="dropbox" title="PNG、JPG、WebP · 最大 32 MB">${icon('plus')}添加参考图</button>`
  $('#records').hidden = !outputs.length
  $('#results').className = 'grid results ' + galleryShape(outputs)
  $('#results').innerHTML = outputs.map(card).join('')
}
async function refresh(force=false) {
  const ticket = ++serial
  const data = await api('styles')
  if (ticket !== serial) return
  const id = data.styles.find(s => s.id === location.hash.slice(1))?.id || data.styles[0]?.id
  const current = id ? await api('style/' + id) : null
  if (ticket !== serial) return
  const changed = JSON.stringify(settings) !== JSON.stringify(data)
  settings = data
  $('#welcome').hidden = !!id
  $('#workspace').hidden = !id
  $('#styleTools').hidden = !id
  if (!id) {
    style = null
    return
  }
  if (id !== style?.id) {
    history.replaceState(null,'','#' + id)
    showDisabled = false
    window.scrollTo(0,0)
  }
  if (changed) {
    const names = new Map()
    for (const s of data.styles) names.set(s.name, (names.get(s.name) || 0) + 1)
    $('#styles').innerHTML = data.styles.map(s => `
      <a href="#${s.id}" title="${esc(s.name)} · ${s.id}">
        ${albumIcon(s.covers ?? (s.cover ? [s.cover] : []))}
        <span class="albumLabel"><span>${esc(s.name)}</span>${names.get(s.name) > 1 ? `<small>${s.id}</small>` : ''}</span>
      </a>`).join('')
  }
  if (changed || id !== style?.id) {
    $('#styles [aria-current]')?.removeAttribute('aria-current')
    $('#styles a[href="#' + id + '"]').setAttribute('aria-current','true')
    revealAlbum()
  }
  if (force || JSON.stringify(style) !== JSON.stringify(current)) {
    const switched = style?.id !== id
    style = current
    if (switched) {
      for (const button of folds) {
        try { setExpanded(button, sessionStorage.getItem(foldKey(button)) !== 'closed') }
        catch { setExpanded(button, true) }
      }
    }
    render()
  }
}

async function upload(files) {
  const id = style.id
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
  if (added && style?.id === id && $('#refs').hidden) $('[aria-controls="refs"]').click()
  const text = '已导入 ' + added + ' 张' + (duplicates ? '，跳过 ' + duplicates + ' 张重复图' : '')
  if (errors.length) popup(text, '<p>' + errors.map(esc).join('<br>') + '</p>')
  else notify(text)
}
function choose() {
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = 'image/png,image/jpeg,image/webp'
  input.multiple = true
  input.onchange = guard(() => upload(input.files))
  input.click()
}

function view(item) {
  const current = style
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
  $('#slice').onclick = guard(() => split(item))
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
async function split(item) {
  const panel = await api('fromimage/' + item.id, {})
  location.href = '/panels#' + panel.id
}

$('#refs').onclick = $('#results').onclick = guard(async event => {
  const button = event.target.closest('button')
  if (!button) return
  const d = button.dataset
  if (d.view || d.split) {
    const item = style.images.find(i => i.id === (d.view || d.split))
    return d.view ? view(item) : split(item)
  }
  if (button.classList.contains('dropbox')) choose()
})
$('#tools').onclick = event => {
  if (event.target.closest('button')) $('#tools').hidePopover()
}
$('#editStyle').onclick = () => editor(style)
$('#copyStyle').onclick = guard(() => copy(style.id))
$('#history').onclick = () => popup('审查记录', style.reviews.map(r =>
  `<p class="notes">v${r.revision}　${esc(r.comment)}</p>`).join(''))
$('#upload').onclick = () => choose()
$('#disabledRefs').onclick = () => {
  showDisabled = !showDisabled
  if ($('#refs').hidden) $('[aria-controls="refs"]').click()
  render()
}
$('#review').onclick = () => handoff(`请按 skills/artstation/SKILL.md 审查画风集合 ${style.id}。${libraryHint()}查看实际参考图和生成图，给出具体差异和改进建议，记录审查意见。修改画风或替换参考图前先让我确认。`, 'AI 审查画风')
$('#create').onclick = () => editor()
$('#first').onsubmit = guard(async event => {
  event.preventDefault()
  const result = await api('create', {name:$('#firstName').value})
  select(result.id)
})
$('#storage').onclick = () => {
  if (!settings) return
  const labels = {reference:'长期参考图',generated:'临时生成图',splits:'临时组件与导出包',panels:'UI 原图'}
  popup('存储位置', Object.entries(settings.paths).map(([key, path]) => `<label>${labels[key]}<code>${esc(path)}</code></label>`).join('') +
    '<p>迁移前备份并复制原文件，修改 artstation.local.json 后重启。</p>')
}
$('#help').onclick = () => popup('使用指南', `
  <p>拖入或粘贴参考图。复制画风 ID，发给 Codex 生图。</p>
  <p>生成图可点「设为参考图」长期保存。</p>
  <p>打开图片，点「拆图」进入 UI 工作台。</p>`)

window.addEventListener('dragover', event => {
  event.preventDefault()
  if (style && !modal.open && event.dataTransfer.types.includes('Files')) $('#drop').hidden = false
})
window.addEventListener('dragleave', event => { if (!event.relatedTarget) $('#drop').hidden = true })
window.addEventListener('drop', guard(async event => {
  event.preventDefault()
  $('#drop').hidden = true
  if (style && !modal.open) await upload(event.dataTransfer.files)
}))
window.addEventListener('paste', guard(async event => {
  if (style && !modal.open && event.clipboardData.files.length) await upload(event.clipboardData.files)
}))
window.addEventListener('hashchange', () => { modal.close(); guard(() => refresh(true))() })
async function poll() {
  try {
    await refresh()
    $('#offline').hidden = true
  } catch {
    $('#offline').hidden = false
  } finally { setTimeout(poll, 3000) }
}
poll()
