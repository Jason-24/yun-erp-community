import { computed, ref, watchEffect } from 'vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import en from 'element-plus/es/locale/lang/en'
import ru from 'element-plus/es/locale/lang/ru'
import english from './en.json'
import russian from './ru.json'

// The source text doubles as the Simplified Chinese catalog and fallback.
export const languages = {
  'zh-CN': { name: '简体中文', element: zhCn, messages: {} },
  en: { name: 'English', element: en, messages: english },
  ru: { name: 'Русский', element: ru, messages: russian },
}

type Locale = keyof typeof languages
const preference = 'yunerp_next_locale'
function isLocale(code: unknown): code is Locale {
  return typeof code === 'string' && Object.hasOwn(languages, code)
}

const saved = localStorage.getItem(preference)
const selected = ref<Locale>(isLocale(saved) ? saved : 'zh-CN')
export const locale = computed(() => selected.value)
export const language = computed(() => languages[locale.value])

export function setLocale(code: unknown) {
  if (!isLocale(code)) return
  selected.value = code
  localStorage.setItem(preference, code)
}

export function t(source: string, params?: Record<string, unknown>): string {
  if (!source) return source
  const messages: Record<string, string> = language.value.messages
  const text = Object.hasOwn(messages, source) ? messages[source] : source
  if (!params) return text
  return text.replace(/\{(\w+)\}/g, (token, name) =>
    Object.hasOwn(params, name) ? String(params[name] ?? '') : token)
}

watchEffect(() => {
  document.documentElement.lang = locale.value
  document.title = t('YunERP · Ozon 跨境电商 ERP')
})
