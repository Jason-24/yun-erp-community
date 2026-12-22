<template>
  <span class="status-pill" :class="`tone-${tone}`">
    <span v-if="dot" class="pill-dot" />
    <slot />
  </span>
</template>

<script setup lang="ts">
withDefaults(defineProps<{
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'accent'
  dot?: boolean
}>(), {
  tone: 'neutral',
  dot: true,
})
</script>

<style scoped>
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  white-space: nowrap;
}
.pill-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.tone-neutral {
  background: var(--erp-surface-muted);
  color: var(--erp-text-secondary);
}
.tone-neutral .pill-dot {
  background: var(--erp-text-muted);
}
.tone-success {
  background: var(--erp-green-soft);
  color: var(--erp-green);
}
.tone-success .pill-dot {
  background: var(--erp-green);
}
.tone-warning {
  background: var(--erp-yellow-soft);
  color: var(--erp-yellow);
}
.tone-warning .pill-dot {
  background: var(--erp-yellow);
}
.tone-danger {
  background: var(--erp-red-soft);
  color: var(--erp-red);
}
.tone-danger .pill-dot {
  background: var(--erp-red);
}
.tone-accent {
  background: var(--erp-blue-soft);
  color: var(--erp-blue);
}
.tone-accent .pill-dot {
  background: var(--erp-blue);
}
</style>
