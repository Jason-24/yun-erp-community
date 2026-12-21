// Dashboard counters use the same Beijing day boundary on every workstation.
const clock = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
export function displayTime(value?: string) {
  if (!value) return '—'
  const iso = value.trim().replace(' ', 'T')
  const date = new Date(/T.*(?:Z|[+-]\d\d:?\d\d)$/i.test(iso) ? iso : iso + 'Z')
  if (Number.isNaN(date.getTime())) return '—'
  return clock.format(date).replace('/', '-')
}
