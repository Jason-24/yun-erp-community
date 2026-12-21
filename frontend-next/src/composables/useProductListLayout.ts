import { computed, onBeforeUnmount, ref } from 'vue'
import { useSessionStore } from '@/stores/session'

export function useProductListLayout() {
  const session = useSessionStore()
  const desktop = window.matchMedia('(min-width: 1160px)')
  const phone = window.matchMedia('(max-width: 740px)')
  const wide = ref(desktop.matches)
  const mobile = ref(phone.matches)
  function onResize() {
    wide.value = desktop.matches
    mobile.value = phone.matches
  }
  desktop.addEventListener('change', onResize)
  phone.addEventListener('change', onResize)
  onBeforeUnmount(() => {
    desktop.removeEventListener('change', onResize)
    phone.removeEventListener('change', onResize)
  })
  return { session, wide, compactList: computed(() => session.readOnly && mobile.value) }
}
