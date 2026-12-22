<template>
  <div class="sk-wrap" :class="`sk-${variant}`" aria-hidden="true">
    <template v-if="variant === 'metrics'">
      <div v-for="i in count" :key="i" class="sk-card">
        <span class="sk-bar w-40" />
        <span class="sk-bar h-lg w-55" />
      </div>
    </template>
    <template v-else-if="variant === 'rows'">
      <div v-for="i in count" :key="i" class="sk-row">
        <span class="sk-thumb" />
        <div class="sk-col">
          <span class="sk-bar w-60" />
          <span class="sk-bar w-35" />
        </div>
        <span class="sk-bar w-20" />
      </div>
    </template>
    <template v-else>
      <div v-for="i in count" :key="i" class="sk-bar" :class="i % 2 === 0 ? 'w-70' : 'w-100'" />
    </template>
  </div>
</template>

<script setup lang="ts">
withDefaults(defineProps<{
  variant?: 'metrics' | 'rows' | 'lines'
  count?: number
}>(), {
  variant: 'rows',
  count: 4,
})
</script>

<style scoped>
.sk-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
@media (max-width: 680px) {
  .sk-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.sk-card {
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid var(--erp-border);
  background: var(--erp-surface);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.sk-rows {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 8px 0;
}
.sk-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 6px;
}
.sk-thumb {
  width: 36px;
  height: 36px;
  border-radius: 7px;
  flex: none;
  background: linear-gradient(90deg, var(--erp-surface-muted) 25%, var(--erp-hover) 50%, var(--erp-surface-muted) 75%);
  background-size: 200% 100%;
  animation: skShimmer 1.4s ease-in-out infinite;
}
.sk-col {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sk-lines {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sk-bar {
  display: block;
  height: 11px;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--erp-surface-muted) 25%, var(--erp-hover) 50%, var(--erp-surface-muted) 75%);
  background-size: 200% 100%;
  animation: skShimmer 1.4s ease-in-out infinite;
}
.sk-bar.h-lg { height: 22px; }
.w-20 { width: 20%; }
.w-35 { width: 35%; }
.w-40 { width: 40%; }
.w-55 { width: 55%; }
.w-60 { width: 60%; }
.w-70 { width: 70%; }
.w-100 { width: 100%; }
@keyframes skShimmer {
  0% { background-position: 100% 0; }
  100% { background-position: -100% 0; }
}
</style>
