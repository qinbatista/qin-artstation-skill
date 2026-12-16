const $ = selector => document.querySelector(selector)
const glyphs = {
  panel:'M3 4h18v16H3zM3 9h18M15 9v11',
  swap:'M3 7h17l-4-4m5 14H4l4 4',
  spark:'M10 5q1 8 8 8-7 1-8 9-1-8-8-9 7 0 8-8ZM18 2v6M15 5h6',
  visible:'M2 12q10-16 20 0-10 16-20 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  hidden:'M3 3l18 18M3 12l3-4m3-2c4-2 9 0 13 6l-3 4M3 12q6 9 13 6',
  plus: 'M12 5v14M5 12h14',
  folder: 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M9 9a3 3 0 1 1 5 2.3q-2 1.2-2 2.7M12 17h.01',
  copy: 'M9 9h12v12H9zM5 15H3V3h12v2',
  close: 'M6 6l12 12M18 6 6 18',
  edit: 'M4 20l5-1L21 7l-4-4L5 15zM14 6l4 4',
  trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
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
const esc = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;")

async function copyReference(text, link) {
  if (link && navigator.clipboard?.write && window.ClipboardItem) {
    try {
      await navigator.clipboard.write([new ClipboardItem({
        'text/plain': new Blob([text], {type:'text/plain'}),
        'text/html': new Blob([link], {type:'text/html'}),
      })])
      return
    } catch { /* Some embedded browsers only allow plain text. */ }
  }
  await navigator.clipboard.writeText(text)
}

export function bindIdentity(button, {type, name, id, url, notify}) {
  const style = type === 'style'
  const kind = style ? '画风集合' : 'UI 拆图面板'
  const subject = `${kind}「${name.replace(/[\r\n]+/g, ' ')}」`
  const label = `Qin Artstation · ${subject} · ID ${id}`
  const text = url ? label + '\n' + url : label
  const link = url && `<a href="${esc(url)}">${esc(label)}</a>`
  button.innerHTML = `<span class="idKind">${style ? '画风' : '拆图'}<span> ID</span></span>
    <span class="idSymbol">${icon(style ? 'spark' : 'split')}</span>
    <span class="idValue">${esc(id)}</span>${icon('copy')}`
  button.setAttribute('aria-label', `复制${style ? '' : ' '}${subject}的 ID ${id}${url ? ' 和链接' : ''}`)
  button.title = (url ? '复制名称、ID 和链接' : '复制名称和 ID') + ' · Shift + 点击只复制 ID'
  button.onclick = async event => {
    const value = event.shiftKey ? id : text
    try {
      await copyReference(value, !event.shiftKey && link)
      notify(event.shiftKey ? '已复制 ID' : url ? '已复制名称、ID 和链接' : '已复制名称和 ID')
    } catch {
      window.prompt('请手动复制', value)
    }
  }
}

export function notifier($) {
  let toastTimer
  return function notify(text) {
    clearTimeout(toastTimer)
    $('#toast').textContent = text
    $('#toast').hidden = false
    const modal = $('#modal')
    if (modal.open) modal.append($('#toast'))
    toastTimer = setTimeout(() => { $('#toast').hidden = true }, 3300)
  }
}
const notify = notifier($)
async function api(action, body, base='/api/') {
  const options = body === undefined ? {} : {
    method:'POST', headers:{'X-Studio':'1','Content-Type':body instanceof File ? 'application/octet-stream':'application/json'},
    body:body instanceof File ? body : JSON.stringify(body)
  }
  const response = await fetch(base + action, options)
  const result = await response.json()
  if (!response.ok) throw new Error(result.error || '操作失败')
  return result
}

export { $, api, esc, icon, notify }
