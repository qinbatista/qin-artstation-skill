const $ = selector => document.querySelector(selector)

export function openSplit(item, {api, popup, guard, icon, esc, refresh}) {
  popup('拆图', `
    <div class="tools">
      <div class="modes"><button data-mode="grid" aria-pressed="true">网格</button><button data-mode="auto">透明间隔</button><button data-mode="manual">手动框选</button></div>
      <div id="sizes" class="actions"><label>行<input id="rows" value="2" type="number" min="1" max="100"></label>
      <label>列<input id="cols" value="2" type="number" min="1" max="100"></label></div>
    </div>
    <div class="viewer"><div id="canvas"><img alt="待拆原图" draggable="false" src="/api/file/${item.id}"><div id="boxes"></div></div></div>
    <p id="hint"></p><div id="regions"></div>
    <footer><small id="size">${item.width} × ${item.height}</small><button id="save" class="primary" disabled>导出图层</button></footer>`, 'large')
  const save = $('#save'), canvas = $('#canvas'), boxes = $('#boxes'), hint = $('#hint')
  const width = item.width, height = item.height
  let mode = 'grid', regions = [], start, version = 0
  function draw(list) {
    boxes.replaceChildren()
    list.forEach((r,i) => {
      const el = document.createElement('span')
      Object.assign(el.style, {left:r.x/width*100+'%',top:r.y/height*100+'%',width:r.w/width*100+'%',height:r.h/height*100+'%'})
      el.textContent = i + 1
      boxes.append(el)
    })
  }
  function render() {
    draw(regions)
    save.disabled = !regions.length
    save.textContent = regions.length ? '导出 ' + regions.length + ' 块' : '导出图层'
    hint.textContent = mode === 'manual' ? '在图上拖动画框，区域不能重叠。未选像素单独保留。' :
      mode === 'auto' ? '按全透明的行或列分隔。可在下方调整图层名。' : '按原图像素拆分，点击下方名称可修改。'
    $('#regions').innerHTML = regions.map((r,i) =>
      `<label>${i+1}<input data-name="${i}" aria-label="图层 ${i+1} 名称" maxlength="80" value="${esc(r.name)}">
        <small>${r.w} × ${r.h}</small>${mode === 'manual' ? `<button class="plain square" aria-label="移除区域" data-remove="${i}">${icon('close')}</button>` : ''}</label>`).join('')
  }
  async function preview(next) {
    const token = ++version
    mode = next
    start = null
    document.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed',b.dataset.mode === mode))
    $('#sizes').hidden = mode !== 'grid'
    canvas.classList.toggle('manual',mode === 'manual')
    regions = []
    render()
    if (mode === 'manual') return
    const spec = {mode, rows:Number($('#rows').value), columns:Number($('#cols').value)}
    hint.textContent = '检查区域中…'
    try {
      const result = await api('preview/' + item.id, spec)
      if (token !== version || !canvas.isConnected) return
      regions = result.regions
      render()
    } catch (error) { if (token === version) hint.textContent = error.message }
  }
  $('.modes').onclick = event => {
    const next = event.target.dataset.mode
    if (next && next !== mode) preview(next)
  }
  $('#sizes').onchange = () => preview('grid')
  $('#regions').oninput = event => { regions[event.target.dataset.name].name = event.target.value }
  $('#regions').onclick = event => {
    const button = event.target.closest('button')
    if (button) { regions.splice(Number(button.dataset.remove),1); render() }
  }
  function coordinates(event) {
    const rect = canvas.getBoundingClientRect()
    const x = Math.round((event.clientX - rect.left) * width / rect.width)
    const y = Math.round((event.clientY - rect.top) * height / rect.height)
    return {x:Math.max(0,Math.min(x,width)),y:Math.max(0,Math.min(y,height))}
  }
  function region(event) {
    const end = coordinates(event)
    return {x:Math.min(start.x,end.x),y:Math.min(start.y,end.y),w:Math.abs(start.x-end.x),h:Math.abs(start.y-end.y),
      name:'Part ' + String(regions.length+1).padStart(2,'0')}
  }
  canvas.onpointerdown = event => {
    if (mode !== 'manual' || !event.isPrimary || event.button !== 0) return
    start = coordinates(event)
    canvas.setPointerCapture(event.pointerId)
  }
  canvas.onpointermove = event => { if (start && event.isPrimary) draw([...regions, region(event)]) }
  canvas.onpointercancel = () => { start = null; draw(regions) }
  canvas.onpointerup = event => {
    if (!start || !event.isPrimary) return
    const r = region(event)
    start = null
    if (r.w && r.h) regions.push(r)
    render()
  }
  save.onclick = guard(async () => {
    const snapshot = JSON.stringify(regions)
    save.textContent = '正在校验图层…'
    try {
      const result = await api('split/' + item.id, {mode:'manual',regions})
      if (!canvas.isConnected || JSON.stringify(regions) !== snapshot) return
      popup('拆图完成', `<p>${result.total} 个区域已导出。压缩包包含分层 PSD、透明 PNG 与坐标清单。</p>
        <footer><a class="primary" href="/api/zip/${result.id}" download>${icon('download')}下载 ZIP</a></footer>`)
      await refresh()
    } finally {
      if (save.isConnected) save.textContent = '导出 ' + regions.length + ' 块'
    }
  })
  preview(mode)
}
