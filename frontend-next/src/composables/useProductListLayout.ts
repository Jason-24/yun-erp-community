import { computed, inject, onBeforeUnmount, ref } from 'vue'

export function useProductListLayout() {
  const demo = inject('demo', ref(false))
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
  return { demo, wide, compactList: computed(() => demo.value && mobile.value) }
}
