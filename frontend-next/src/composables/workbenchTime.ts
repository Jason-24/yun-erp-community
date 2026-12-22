import { computed } from 'vue'
import { locale } from '@/i18n'

// Dashboard counters use the same Beijing day boundary on every workstation.
const clock = computed(() => new Intl.DateTimeFormat(locale.value, {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}))
export function displayTime(value?: string) {
  if (!value) return '—'
  const iso = value.trim().replace(' ', 'T')
  const date = new Date(/T.*(?:Z|[+-]\d\d:?\d\d)$/i.test(iso) ? iso : iso + 'Z')
  if (Number.isNaN(date.getTime())) return '—'
  const formatted = clock.value.format(date)
  return locale.value === 'zh-CN' ? formatted.replace('/', '-') : formatted
}
