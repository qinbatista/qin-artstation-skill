import { bindIdentity, esc, icon, notifier } from './common.js'

const markup = `<div class="library">
<main id="workspace" hidden>
  <div id="collections" class="panelList"></div>
  <div id="galleryTools" class="addRow" hidden>
    <button id="create" class="addPanel" title="新建画风集合" aria-label="新建画风集合"><span data-icon="plus"></span></button>
    <button class="plain square" popovertarget="tools" aria-label="更多操作" title="更多操作"><span data-icon="more"></span></button>
  </div>
  <div id="tools" class="menu" popover>
    <button id="storage"><span data-icon="folder"></span>存储位置</button>
    <button id="help"><span data-icon="help"></span>使用指南</button>
  </div>
</main>
<template id="collection">
  <article class="panel">
    <div class="panelHeader">
      <h2><button class="fold" aria-expanded="true"><span class="name"></span></button></h2>
      <button class="copyStyle"></button>
      <button class="options plain square" aria-label="集合操作" title="集合操作"><span data-icon="more"></span></button>
      <div class="menu" popover>
        <button class="rename"><span data-icon="edit"></span>重命名</button>
        <button class="delete"><span data-icon="trash"></span>删除</button>
      </div>
    </div>
    <div class="body">
      <div class="referenceRow" role="group" aria-label="参考图">
        <div class="strip"><div class="sources"></div></div>
        <button class="dropbox" aria-label="添加参考图"><span data-icon="plus"></span></button>
      </div>
      <details class="records" hidden>
        <summary><span data-icon="chevron"></span>生成记录</summary>
        <div class="strip" role="group" aria-label="生成记录"><div class="results"></div></div>
      </details>
    </div>
  </article>
</template>
<dialog id="modal" aria-labelledby="modalTitle"></dialog>
<div id="toast" role="status" aria-live="polite" hidden></div>
</div>`

export function mountGallery(host, adapter) {
  host.innerHTML = markup
  const $ = selector => host.querySelector(selector)
  const modal = $('#modal')
  const workspace = $('#workspace')
  const { api, splitView, split } = adapter
  const notify = adapter.notify || notifier($)
  for (const scope of [host, $('#collection').content]) {
    scope.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon) })
  }
  const panels = new Map()
  let settings, serial = 0
  const engines = {agent:'Codex', pattern:'本地纹样', local:'本机模型'}

  function guard(fn) {
    return async event => {
      const button = event?.target?.closest?.('button') || event?.submitter
      if (button) button.disabled = true
      try { await fn(event) }
      catch (error) { notify(error.message) }
      finally { if (button) button.disabled = false }
    }
  }

  function popup(title, content, kind='') {
    host.append($('#toast'))
    modal.className = kind
    modal.innerHTML = `<div class="line dialogTitle"><h2 id="modalTitle">${esc(title)}</h2><button aria-label="关闭" class="plain square close">${icon('close')}</button></div>${content}`
    $('.close').onclick = () => modal.close()
    if (!modal.open) modal.showModal()
    modal.scrollTop = 0
  }
  modal.onclose = () => { host.append($('#toast')); modal.innerHTML = '' }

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
  function editor(current) {
    popup(current ? '重命名' : '新建画风集合', `<form id="editor">
      <input required autofocus name="name" aria-label="集合名称" placeholder="集合名称" autocomplete="off" value="${esc(current?.name || '')}">
      <footer><button class="primary">${current ? '保存' : '创建'}</button></footer></form>`)
    if (current) $('#editor input').select()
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

  function confirmDelete({id, name, revision}) {
    popup('删除集合', `<p>确定删除「${esc(name)}」（${esc(id)}）吗？</p>
      <p>集合将从画风库移除。原图、生成记录和已有拆图会保留。</p>
      <footer><button id="cancel" autofocus>取消</button><button id="deleteStyle" class="delete">删除</button></footer>`)
    $('#cancel').onclick = () => modal.close()
    $('#deleteStyle').onclick = guard(async () => {
      await api('delete/' + id, {revision})
      modal.close()
      await refresh()
      notify('已删除集合')
    })
  }

  function setupMenu(button, menu) {
    button.setAttribute('popovertarget', menu.id)
    // The card's delegated action handler disables buttons before the native popover opens.
    button.onclick = event => event.stopPropagation()
    menu.onbeforetoggle = event => {
      if (event.newState !== 'open') return
      const rect = button.getBoundingClientRect()
      const media = button.closest('.media')?.getBoundingClientRect()
      const width = parseFloat(getComputedStyle(menu).width)
      const gap = 8, height = media ? 164 : 120
      const fitsRight = media && innerWidth - media.right >= width + gap * 2
      if (media && (fitsRight || media.left >= width + gap * 2)) {
        const left = fitsRight ? media.right + gap : media.left - gap - width
        const top = Math.max(gap, Math.min(media.top, innerHeight - height))
        menu.style.right = innerWidth - left - width + 'px'
        menu.style.top = top + 'px'
        menu.style.bottom = 'auto'
        menu.style.maxHeight = Math.max(0, innerHeight - top - gap) + 'px'
        return
      }
      const below = innerHeight - rect.bottom
      const up = below < height && rect.top > below
      menu.style.right = Math.max(gap, innerWidth - Math.max(width + gap, rect.right)) + 'px'
      menu.style.top = up ? 'auto' : rect.bottom + 4 + 'px'
      menu.style.bottom = up ? innerHeight - rect.top + 4 + 'px' : 'auto'
      menu.style.maxHeight = Math.max(0, (up ? rect.top : below) - 12) + 'px'
    }
    menu.onclick = event => {
      if (event.target.closest('button, a')) menu.hidePopover()
    }
  }

  function galleryShape(images) {
    if (!images.length || images.some(i => !i.width || !i.height)) return ''
    if (images.every(i => i.width >= i.height * 1.55)) return 'wide'
    if (images.every(i => i.width < i.height * .81)) return 'tall'
    return ''
  }
  function inputPreview(job, id) {
    return adapter.inputPreview?.(job, id) || '/api/input/' + job + '?image=' + id
  }
  function inputLabel(target, count) {
    return target ? '原图' : count > 1 ? '参考图 × ' + count : '参考图'
  }
  function inputGrid(job, target, inputs) {
    const ids = target ? [target] : inputs.slice(0, 4)
    const extra = !target && inputs.length > ids.length ? `<small>+${inputs.length - ids.length}</small>` : ''
    return `<span class="inputGrid" data-count="${ids.length}">${ids.map((id, i) =>
      `<img alt="${target ? '用户原图' : '参考图 ' + (i + 1)}" src="${esc(inputPreview(job, id))}">`).join('')}${extra}</span>`
  }
  async function loadSubmission(thumb, item) {
    const template = document.createElement('template')
    template.innerHTML = inputGrid(item.job, item.target, item.inputs)
    const grid = template.content.firstElementChild
    const images = [...grid.querySelectorAll('img')]
    grid.hidden = true
    thumb.append(grid)
    await Promise.all(images.map(img => img.decode().catch(() => { img.hidden = true })))
    if (images.every(img => img.hidden)) {
      grid.remove()
      return null
    }
    return grid
  }
  function setupComparison(card, item) {
    const thumb = card.querySelector('.thumb')
    const output = thumb.querySelector('img')
    const toggle = card.querySelector('.toggleSubmission')
    const label = toggle.querySelector('span')
    const error = card.querySelector('.inputError')
    let pinned = null, hovering = false, preview, loading = false
    function update() {
      const requested = pinned ?? hovering
      if (requested && preview === undefined && !loading) {
        loading = true
        loadSubmission(thumb, item).catch(() => null).then(content => {
          loading = false
          preview = content
          update()
        })
      }
      const showing = requested && !!preview
      if (preview) preview.hidden = !showing
      output.hidden = showing
      error.hidden = !requested || preview !== null
      label.textContent = pinned && preview !== null ? '显示生成图' : '显示' + inputLabel(item.target, item.inputs.length)
    }
    thumb.onpointerenter = event => {
      if (event.pointerType !== 'mouse' || thumb.classList.contains('missing')) return
      hovering = true
      update()
    }
    thumb.onpointerleave = thumb.onpointercancel = () => {
      hovering = false
      if (pinned === false) pinned = null
      update()
    }
    // Mouse users already compare on hover. Keep manual comparison for touch and keyboard.
    card.querySelector('.resultOptions').addEventListener('click', event => {
      toggle.hidden = event.pointerType === 'mouse' && !pinned
    })
    toggle.onclick = event => {
      pinned = !pinned || preview === null
      if (!pinned) {
        // Keep the output visible if closing the popover uncovers the thumbnail under the pointer.
        const rect = thumb.getBoundingClientRect()
        if (event.clientX < rect.left || event.clientX >= rect.right ||
            event.clientY < rect.top || event.clientY >= rect.bottom) pinned = null
      }
      if (preview === null) preview = undefined
      update()
    }
    update()
  }
  function resultActions(item) {
    const record = item.job
      ? `<button data-record="${item.job}">${icon('history')}步骤与提示词</button>`
      : `<button data-view="${item.id}">${icon('eye')}查看详情</button>`
    const toggle = item.inputs?.length ? `<button class="toggleSubmission">${icon('swap')}<span></span></button>` : ''
    const remove = settings.deleteResult && item.job
      ? `<button class="deleteResult" data-delete-result="${item.job}">${icon('trash')}删除文件</button>` : ''
    return `<button class="resultOptions square" aria-label="生成图操作 ${esc(item.name)}">${icon('more')}</button>
      <div id="result-actions-${item.id}" class="menu resultMenu" popover>
        ${record}
        ${item.available ? toggle + remove : ''}
      </div>`
  }
  function card(item) {
    const generated = item.kind === 'generated'
    const disabled = !item.active ? '<small class="badge">已停用</small>' : ''
    const ratio = `${item.width || 16}/${item.height || 9}`
    const thumb = item.available ? `<button class="thumb" style="--ratio:${ratio}" data-view="${item.id}" data-job="${item.job || ''}" title="${item.inputs ? '' : esc(item.name)}" aria-label="预览 ${esc(item.name)}">
      <img alt="${esc(item.name)}" src="${esc(item.preview || '/api/thumb/' + item.id)}" loading="lazy">${disabled}</button>`
      : `<div class="missing thumb" style="--ratio:${ratio}">文件已清理<small>${esc(item.name)}</small></div>`
    const actions = generated ? resultActions(item) : item.available
      ? `<button data-split="${item.id}" class="square" title="拆图" aria-label="拆图 ${esc(item.name)}">${icon('split')}</button>` : ''
    return `<div class="card"><div class="media">${thumb}
      ${item.inputs?.length ? '<small class="badge inputError" hidden>素材缺失</small>' : ''}${actions}</div></div>`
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
  function renderStrip(row, images) {
    const shape = galleryShape(images)
    row.classList.toggle('wide', shape === 'wide')
    row.classList.toggle('tall', shape === 'tall')
    row.innerHTML = images.map(card).join('')
    images.forEach((item, index) => {
      const card = row.children[index]
      if (item.kind === 'generated') setupMenu(card.querySelector('.resultOptions'), card.querySelector('.resultMenu'))
      if (item.available && item.inputs?.length) setupComparison(card, item)
    })
    for (const img of row.querySelectorAll('img')) {
      img.onerror = () => {
        const button = img.closest('button')
        button.classList.add('missing')
        button.textContent = img.alt + ' · 重试'
        button.onclick = event => {
          event.stopPropagation()
          button.classList.remove('missing')
          button.replaceChildren(img)
          button.onclick = null
          img.src = img.src
        }
      }
    }
    syncArrows(row)
  }
  function createPanel(id) {
    const root = $('#collection').content.firstElementChild.cloneNode(true)
    const find = selector => root.querySelector(selector)
    const fold = find('.fold')
    const name = find('.name')
    const body = find('.body')
    const menu = find('.menu')
    const sources = find('.sources')
    const records = find('.records')
    const results = find('.results')
    const key = 'artstation.fold.' + id + '.refs'
    let style, historyRequest = 0

    root.dataset.style = id
    root.tabIndex = -1
    name.id = 'name-' + id
    name.onpointerenter = () => { name.title = name.scrollWidth > name.clientWidth ? name.textContent : '' }
    root.setAttribute('aria-labelledby', name.id)
    body.id = 'body-' + id
    fold.setAttribute('aria-controls', body.id)
    menu.id = 'actions-' + id
    setupMenu(find('.options'), menu)
    setupStrip(sources)
    setupStrip(results)
    const copyStyle = find('.copyStyle')
    copyStyle.textContent = id
    const add = find('.dropbox')
    add.title = adapter.formats || 'PNG、JPG、WebP · 最大 32 MB'
    add.onclick = () => choose(id)
    find('.rename').onclick = () => editor(style)
    find('.delete').onclick = () => confirmDelete(style)

    function setExpanded(expanded) {
      fold.setAttribute('aria-expanded', expanded)
      body.hidden = !expanded
      if (!expanded) records.open = false
      try { sessionStorage.setItem(key, expanded ? 'open' : 'closed') }
      catch { /* Storage can be unavailable in private browsing. */ }
    }
    try { setExpanded(sessionStorage.getItem(key) !== 'closed') }
    catch { setExpanded(true) }
    find('.panelHeader').onclick = event => {
      if (event.target === event.currentTarget || fold.contains(event.target)) setExpanded(body.hidden)
    }

    function renderSources() {
      const selected = style.references.filter(i => i.active)
      sources.parentElement.hidden = !selected.length
      renderStrip(sources, selected)
    }

    const renderHistory = guard(async () => {
      const request = ++historyRequest
      if (!records.open) return renderStrip(results, [])
      const outputs = settings.jobHistory
        ? await api('results/' + id)
        : (await api('style/' + id)).images.filter(i => i.kind === 'generated').reverse()
      if (!records.open || request !== historyRequest) return
      renderStrip(results, outputs)
    })
    records.ontoggle = renderHistory
    const summary = records.querySelector('summary')
    let peeking = false
    summary.onpointerenter = event => {
      if (event.pointerType !== 'mouse' || records.open) return
      peeking = true
      records.open = true
    }
    records.onpointerleave = () => {
      if (peeking) records.open = false
      peeking = false
    }
    // Keep a hovered strip open when the user clicks it or enters it by keyboard.
    records.addEventListener('click', event => {
      if (peeking && summary.contains(event.target)) event.preventDefault()
      peeking = false
    }, true)
    results.onfocusin = () => { peeking = false }
    sources.oncontextmenu = event => {
      const thumb = event.target.closest('[data-view]')
      if (thumb) { event.preventDefault(); thumb.click() }
    }
    sources.onclick = results.onclick = guard(async event => {
      const button = event.target.closest('button')
      if (!button) return
      const data = button.dataset
      if (data.split) return split(data.split, id, handoff)
      if (data.record) return showRecord(await api('job/' + data.record))
      if (data.deleteResult) return confirmDeletion(await api('job/' + data.deleteResult))
      if (data.job) {
        const job = await api('job/' + data.job)
        return view(job, job.output)
      }
      if (data.view) {
        const current = await api('style/' + id)
        view(current, current.images.find(i => i.id === data.view))
      }
    })

    function update(next) {
      const previous = style
      style = next
      if (previous?.name !== style.name) {
        name.textContent = style.name
        bindIdentity(copyStyle, {type:'style', name:style.name, id, notify})
      }
      if (JSON.stringify(previous?.references) !== JSON.stringify(style.references)) renderSources()
      records.hidden = !style.latest
      if (records.hidden) records.open = false
      if (records.open && (previous?.latest !== style.latest || previous?.resultCount !== style.resultCount)) renderHistory()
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
    if (!settings) return
    const job = /^#job\/([0-9a-f]{12})$/.exec(location.hash)
    if (job) return openRecord(job[1])
    panels.get(location.hash.slice(1))?.reveal()
  }
  const openRecord = guard(async id => {
    const record = await api('job/' + id)
    if (workspace.hidden || location.hash !== '#job/' + id) return
    if (!record.output) return notify('此任务尚无生成图')
    panels.get(record.style)?.reveal()
    showRecord(record)
  })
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
    $('#galleryTools').hidden = false
    if (first && !workspace.hidden) followLink()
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
    if (added && !workspace.hidden) panels.get(id)?.reveal()
    const text = '已导入 ' + added + ' 张' + (duplicates ? '，跳过 ' + duplicates + ' 张重复图' : '')
    if (errors.length) popup(text, '<p>' + errors.map(esc).join('<br>') + '</p>')
    else notify(text)
  }
  function choose(id) {
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = adapter.accept || 'image/png,image/jpeg,image/webp'
    input.multiple = true
    input.onchange = guard(() => upload(id, input.files))
    input.click()
  }

  function confirmDeletion({id, output}) {
    if (!output?.available) throw new Error('生成文件已不存在')
    popup('删除生成文件？', `<div class="deletePreview">
        <img alt="待删除的生成图" src="${esc(output.preview || '/api/thumb/' + output.id)}">
        <strong>${esc(output.name)}</strong>
      </div>
      <p>将永久删除这张生成图并从列表移除。提交的素材、提示词和拆图底图会保留。</p>
      <footer><button id="cancelDelete" autofocus>取消</button>
        <button id="confirmDelete">${icon('trash')}删除文件</button></footer>`)
    $('#cancelDelete').onclick = () => modal.close()
    $('#confirmDelete').onclick = guard(async () => {
      await api('deleteresult/' + output.id, {job:id, confirm:true})
      modal.close()
      await refresh()
      notify('已删除生成文件')
    })
  }

  function showRecord(record) {
    const {snapshot, output, steps, engine, versions = []} = record
    const target = snapshot.source || snapshot.edit
    const sources = snapshot.references.map(ref => ref.id)
    const submitted = sources.length ? `<figure>
      ${inputGrid(record.id, target, sources)}
      <figcaption>${target ? '提交原图' : inputLabel(null, sources.length)}</figcaption>
    </figure><span aria-hidden="true">→</span>` : ''
    const prepared = snapshot.prompts
    const rendered = steps.findLast(step => step.kind === 'render')
    const final = rendered?.prompt || prepared?.final || record.prompt
    const title = engine === 'pattern' && prepared ? '纹样种子' : rendered ? '实际使用的提示词' : prepared ? '预备提示词' : '原记录提示词'
    const when = value => new Date(value * 1000).toLocaleString('zh-CN', {hour12:false})
    const fields = []
    if (prepared?.request && prepared.request !== record.prompt) fields.push(['原始需求', prepared.request])
    if (record.prompt !== final) fields.push(['本次要求', record.prompt])
    if (snapshot.stylePrompt) fields.push([`画风通用提示词 · ${snapshot.stylePrompt.count} 张参考图`, snapshot.stylePrompt.text])
    if (snapshot.notes) fields.push(['画风规则与备注', snapshot.notes])
    if (prepared?.common) fields.push(['基础生成指令', prepared.common])
    if (prepared && prepared.final !== final) fields.push(['预备提示词', prepared.final])
    const inputs = snapshot.references.map((ref, index) => {
      const source = ref.id === target
      return `<details><summary>图 ${index + 1} · ${source ? '编辑底图' : '画风参考'} · ${esc(ref.id)}</summary>
        <img loading="lazy" src="${esc(inputPreview(record.id, ref.id))}" alt="图 ${index + 1} 素材预览">
        ${ref.name ? `<p>${esc(ref.name)}</p>` : ''}<code>SHA-256 ${esc(ref.sha)}</code></details>`
    }).join('')
    const rounds = (record.rounds || []).map(round => {
      const verdict = {retry:'修改后重试', accepted:'已通过', unchecked:'未记录验证'}[round.verdict]
      const lines = [['实际使用的提示词', round.sentPrompt], ['验证提示词', round.checkPrompt],
        ['核对结果', round.feedback], ['下一轮提示词', round.nextPrompt]]
      return `<details class="generationRound"><summary>第 ${round.number} 轮 · ${verdict}</summary>
        ${lines.filter(([, value]) => value).map(([label, value]) =>
          `<strong>${label}</strong><p>${esc(value)}</p>`).join('')}
        <code>SHA-256 ${esc(round.sha)}</code></details>`
    }).join('')
    const timeline = steps.map(step => {
      const expose = step.prompt && step !== rendered
      const prefix = {note:'补录 · ', legacy:'旧记录 · '}[step.kind] || ''
      return `<li><strong>${prefix}${esc(step.name)}</strong>
        <time>${when(step.created)}</time>${step.detail ? `<p>${esc(step.detail)}</p>` : ''}
        ${expose ? `<details><summary>步骤提示词</summary><p>${esc(step.prompt)}</p></details>` : ''}</li>`
    }).join('')
    const picker = versions.length > 1 ? `<select id="versions" aria-label="同一原图的生成记录">
      ${versions.map((version, index) => `<option value="${esc(version.id)}" ${version.id === record.id ? 'selected' : ''}>第 ${index + 1} 次 · ${when(version.created)}</option>`).join('')}
    </select>` : ''
    popup('生成记录', `${picker}<div class="recordGrid">
      <section class="provenance">
        <div class="comparisonPair">
          ${submitted}
          <figure>
            ${output.available ? `<img src="${esc(output.preview || '/api/thumb/' + output.id)}" alt="生成图预览">` : '<p>文件已清理</p>'}
            <figcaption>${sources.length ? '生成图' : '文字生成'}</figcaption>
          </figure>
        </div>
        <h3>${esc(snapshot.name)} · v${snapshot.revision}</h3>
        <p>${engines[engine]} · ${output.width} × ${output.height} · ${output.ext.toUpperCase()}</p>
        <p>任务 ${record.id}</p>
        <details><summary>成图 · ${output.id}</summary><code>SHA-256 ${esc(output.sha)}</code></details>
        <h3>输入顺序</h3>${inputs || '<p>纯文本生成</p>'}
        <button id="copyRecord">${icon('copy')}复制完整记录</button>
      </section>
      <section class="process">
        <h3>生成步骤</h3><ol>${timeline}</ol>
        ${rounds ? `<div class="rounds">${rounds}</div>` : ''}
        <div class="line"><h3>${title}</h3><button id="copyPrompt">${icon('copy')}复制提示词</button></div>
        <p class="finalPrompt" tabindex="0">${esc(final)}</p>
        ${fields.map(([label, value]) => `<details><summary>${label}</summary><p>${esc(value)}</p></details>`).join('')}
      </section></div>`, 'recordDialog')
    const select = $('#versions')
    if (select) select.onchange = guard(async () => {
      const id = select.value
      try {
        const next = await api('job/' + id)
        if (!modal.open || !select.isConnected || select.value !== id) return
        showRecord(next)
        $('#versions')?.focus()
      } catch (error) {
        if (select.value === id) select.value = record.id
        throw error
      }
    })
    $('#copyPrompt').onclick = guard(() => copy(final))
    $('#copyRecord').onclick = guard(() => copy(JSON.stringify(record, null, 2)))
    for (const image of modal.querySelectorAll('.provenance img')) {
      image.onerror = () => {
        const missing = document.createElement('small')
        missing.textContent = '图片不可用'
        image.replaceWith(missing)
      }
    }
  }

  function previewButton(id, glyph, label) {
    return `<button class="plain square${glyph === 'trash' ? ' remove' : ''}" id="${id}" title="${label}" aria-label="${label}">${icon(glyph)}</button>`
  }

  function view(current, item) {
    if (!item) throw new Error('图片已变更，请刷新后重试')
    const url = esc(item.url || '/api/file/' + item.id)
    const credit = [item.sourceUrl, ...(item.alternateSourceUrls || [])]
      .filter(link => /^https?:\/\//.test(link))
      .map((link, i) => `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">来源${i || ''} ↗</a>`).join('')
    const reference = item.kind === 'reference'
    const generated = item.kind === 'generated'
    const job = current.output ? current : current.jobs.find(j => j.result === item.id)
    const archives = current.splits.filter(s => s.image === item.id).map(s =>
      `<a href="/api/zip/${s.id}" download>${icon('download')}${s.total} 块 · ${new Date(s.created*1000).toLocaleString()}</a>`).join('')
    const prompt = !current.output && job
      ? `<details><summary>提示词 · ${engines[job.engine]}</summary><p>${esc(job.prompt)}</p></details>` : ''
    const extras = credit + archives + prompt
    const canDelete = generated && settings.deleteResult && current.output
    popup(item.name, `
      <div class="previewActions" role="group" aria-label="图片操作">
        ${!reference ? previewButton('slice', 'split', '拆图') : ''}
        ${generated ? previewButton('use', 'image', '设为参考图') : ''}
        ${(job?.canReplace ?? job?.edit) ? previewButton('replace', 'swap', '替换原参考图') : ''}
        ${extras ? previewButton('previewMore', 'more', '更多操作') : ''}
        <a class="plain square" href="${url}" download="${esc(item.id + '.' + item.ext)}" title="下载原图" aria-label="下载原图">${icon('download')}</a>
        ${reference ? previewButton('use', item.active ? 'trash' : 'plus', item.active ? '从集合移除' : '重新启用') : ''}
        ${canDelete ? previewButton('deleteResult', 'trash', '删除生成文件') : ''}
      </div>
      ${extras ? `<div class="menu" id="previewExtras" popover>${extras}</div>` : ''}
      <div class="viewer"><img src="${url}" alt="${esc(item.name)}"></div>`, 'imageDialog')
    const title = $('#modalTitle')
    title.title = item.name
    const size = document.createElement('small')
    title.after(size, $('.previewActions'))
    if (item.width && item.height) size.textContent = item.width + ' × ' + item.height
    const image = $('.viewer img')
    image.onload = () => {
      size.textContent = image.naturalWidth + ' × ' + image.naturalHeight
    }
    if (extras) setupMenu($('#previewMore'), $('#previewExtras'))
    if (canDelete) $('#deleteResult').onclick = () => confirmDeletion(current)
    if ($('#slice')) $('#slice').onclick = guard(() => split(item.id, current.style || current.id, handoff))
    if ($('#replace')) $('#replace').onclick = guard(async () => {
      await api('promote/' + item.id, {replace:true})
      modal.close()
      await refresh()
      notify('已替换，原图仍保留')
    })
    if ($('#use')) $('#use').onclick = guard(async () => {
      let label
      if (generated) {
        const result = await api('promote/' + item.id, {})
        label = result.duplicate ? '参考库中已有这张图片' : '已保存到长期参考库'
      } else {
        await api('update/' + current.id, {revision:current.revision,[item.active ? 'disable':'enable']:[item.id]})
        label = item.active ? '已从集合移除，原图仍保留' : '已启用'
      }
      modal.close()
      await refresh()
      notify(label)
    })
  }
  setupMenu($('[popovertarget="tools"]'), $('#tools'))
  function closeResultMenu() {
    $('.resultMenu:popover-open')?.hidePopover()
  }
  window.addEventListener('resize', closeResultMenu)
  window.addEventListener('scroll', event => {
    if (!event.target.closest?.('.resultMenu')) closeResultMenu()
  }, true)
  $('#create').onclick = () => editor()
  $('#storage').hidden = adapter.storage === false
  $('#storage').onclick = () => {
    if (!settings) return
    const labels = {reference:'长期参考图',generated:'临时生成图',splits:'临时组件与导出包',panels:'UI 原图'}
    popup('存储位置', Object.entries(settings.paths).map(([key, path]) => `<label>${labels[key]}<code>${esc(path)}</code></label>`).join('') +
      '<p>迁移前备份并复制原文件，修改 artstation.local.json 后重启。</p>')
  }
  $('#help').onclick = () => popup('使用指南', `
    <p>点底部的＋新建集合。点集合内的＋选图，也可以拖入或粘贴。</p>
    <p>点击标题栏右侧的 Style ID 即可复制画风 ID。</p>
    <p>鼠标移到「生成记录」上展开，点击可保持展开。移到生成图上查看原图，点「⋯」查看步骤与提示词或删除文件。</p>
    <p>打开图片，点「拆图」处理 UI 素材。</p>`)

  function panelAt(event) {
    if (modal.open) return
    const root = event.composedPath().find(el => el.matches?.('.panel') && workspace.contains(el))
    if (root) return root
    if (panels.size === 1) return workspace.querySelector('.panel')
  }
  function clearDrop() {
    splitView?.classList.remove('over')
    $('.panel.dragging')?.classList.remove('dragging')
  }
  window.addEventListener('dragover', event => {
    event.preventDefault()
    if (!event.dataTransfer.types.includes('Files')) return
    if (splitView && !splitView.hidden) return splitView?.classList.add('over')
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
    if (splitView && !splitView.hidden) return adapter.importPanel(files)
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

  function reset() {
    modal.close()
    clearDrop()
    $('#toast').hidden = true
  }
  return { refresh, followLink, reset, workspace }
}
