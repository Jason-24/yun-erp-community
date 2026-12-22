<template>
  <div class="svg-chart" @mouseleave="hovered = -1">
    <svg :viewBox="`0 0 ${W} ${H}`" class="svg-canvas" role="img" :aria-label="ariaLabel">
      <defs>
        <linearGradient :id="gradId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--erp-chart-fill-1)" />
          <stop offset="100%" stop-color="var(--erp-chart-fill-2)" />
        </linearGradient>
      </defs>

      <!-- Horizontal gridlines & Y labels -->
      <g v-for="(tick, idx) in yTicks" :key="'y-' + idx">
        <line
          :x1="padL"
          :y1="tick.y"
          :x2="W - padR"
          :y2="tick.y"
          :stroke="tick.isZero ? 'var(--erp-border-strong)' : 'var(--erp-border-light)'"
          :stroke-dasharray="tick.isZero ? '' : '3 3'"
        />
        <text :x="padL - 8" :y="tick.y + 4" text-anchor="end" class="axis-label">
          {{ tick.label }}
        </text>
      </g>

      <!-- Area + Line mode -->
      <template v-if="mode === 'area' && validCoords.length">
        <path v-if="areaPath" :d="areaPath" :fill="`url(#${gradId})`" />
        <path v-if="linePath" :d="linePath" fill="none" stroke="var(--erp-chart-line)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
      </template>

      <!-- Bar mode (supports negative values) -->
      <template v-if="mode === 'bar'">
        <g v-for="(pt, idx) in points" :key="'bar-' + idx">
          <rect
            v-if="pt.value != null"
            :x="pt.x - barWidth / 2"
            :y="pt.barY"
            :width="barWidth"
            :height="Math.max(2, pt.barH)"
            rx="3"
            :fill="pt.value < 0 ? 'var(--erp-red)' : hovered === idx ? 'var(--erp-blue)' : 'var(--erp-chart-line)'"
            :opacity="hovered === -1 || hovered === idx ? 0.92 : 0.45"
          />
          <circle v-else :cx="pt.x" :cy="zeroY" r="2.2" fill="var(--erp-border-strong)" />
        </g>
      </template>

      <!-- Hover guide & active point -->
      <g v-for="(pt, idx) in points" :key="'pt-' + idx">
        <line
          v-if="hovered === idx"
          :x1="pt.x"
          :y1="padT"
          :x2="pt.x"
          :y2="padT + plotH"
          stroke="var(--erp-blue)"
          stroke-opacity="0.32"
          stroke-dasharray="2 2"
        />
        <circle
          v-if="mode === 'area' && pt.value != null"
          :cx="pt.x"
          :cy="pt.y"
          :r="hovered === idx ? 4.5 : points.length <= 14 ? 3 : 0"
          fill="var(--erp-surface)"
          :stroke="pt.value < 0 ? 'var(--erp-red)' : 'var(--erp-chart-line)'"
          stroke-width="2"
        />
        <text
          v-if="pt.showXLabel"
          :x="pt.x"
          :y="H - 6"
          text-anchor="middle"
          class="axis-label"
          :class="{ 'is-active': hovered === idx }"
        >
          {{ pt.shortLabel }}
        </text>
      </g>
    </svg>

    <!-- Accessible hit targets overlay (preserves keyboard & click support) -->
    <div class="hit-layer" :style="{ left: (padL / W) * 100 + '%', right: (padR / W) * 100 + '%' }">
      <button
        v-for="(pt, idx) in points"
        :key="'hit-' + idx"
        type="button"
        class="hit-col trend-col"
        :title="pt.ariaLabel"
        :aria-label="pt.ariaLabel"
        @mouseenter="onHover(idx)"
        @focus="onHover(idx)"
        @blur="hovered = -1"
        @click="emit('select', items[idx], idx)"
      >
        <i v-if="pt.value != null" class="bar-marker" :class="{ loss: pt.value < 0 }" aria-hidden="true" />
      </button>
    </div>

    <!-- Floating tooltip -->
    <div
      v-if="hovered >= 0 && points[hovered]"
      class="chart-tooltip"
      :style="{ left: tooltipLeft + '%' }"
    >
      <span class="tip-title">{{ points[hovered].tooltipTitle }}</span>
      <strong class="tip-val" :class="{ 'is-neg': (points[hovered].value ?? 0) < 0 }">
        {{ points[hovered].tooltipValue }}
      </strong>
      <small v-if="points[hovered].tooltipSub">{{ points[hovered].tooltipSub }}</small>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

export interface ChartPointInput {
  key: string
  label: string
  shortLabel?: string
  value: number | null
  formattedValue?: string
  subLabel?: string
  ariaLabel?: string
}

const props = withDefaults(defineProps<{
  items: ChartPointInput[]
  mode?: 'area' | 'bar'
  unitPrefix?: string
  height?: number
  ariaLabel?: string
}>(), {
  mode: 'area',
  unitPrefix: '',
  height: 176,
  ariaLabel: '',
})

const emit = defineEmits<{
  (e: 'select', item: ChartPointInput, index: number): void
  (e: 'hover', item: ChartPointInput | undefined): void
}>()

const gradId = 'erp-grad-' + Math.random().toString(36).slice(2, 9)
const hovered = ref(-1)

const W = 600
const H = computed(() => props.height)
const padL = 50
const padR = 16
const padT = 16
const padB = 26
const plotW = W - padL - padR
const plotH = computed(() => H.value - padT - padB)

const bounds = computed(() => {
  const nums = props.items.map(i => i.value).filter((v): v is number => v != null && Number.isFinite(v))
  if (!nums.length) return { min: 0, max: 100 }
  const rawMax = Math.max(...nums, 0)
  const rawMin = Math.min(...nums, 0)
  const padTop = rawMax > 0 ? rawMax * 1.15 : 10
  const padBot = rawMin < 0 ? rawMin * 1.15 : 0
  if (padTop === padBot) return { min: 0, max: 100 }
  return { min: padBot, max: padTop }
})

const toY = (val: number) => {
  const span = bounds.value.max - bounds.value.min || 1
  return padT + ((bounds.value.max - val) / span) * plotH.value
}

const zeroY = computed(() => toY(0))

function formatAxis(val: number) {
  const abs = Math.abs(val)
  const sign = val < 0 ? '-' : ''
  let body = String(Math.round(abs))
  if (abs >= 1_000_000) body = (abs / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M'
  else if (abs >= 1_000) body = (abs / 1_000).toFixed(1).replace(/\.0$/, '') + 'k'
  return `${sign}${props.unitPrefix}${body}`
}

const yTicks = computed(() => {
  const { min, max } = bounds.value
  const steps = 3
  const list: { y: number; label: string; isZero: boolean }[] = []
  for (let i = 0; i <= steps; i++) {
    const val = max - ((max - min) / steps) * i
    list.push({
      y: toY(val),
      label: formatAxis(val),
      isZero: Math.abs(val) < (max - min) * 0.02,
    })
  }
  if (min < 0 && !list.some(t => t.isZero)) {
    const zY = zeroY.value
    const filtered = list.filter(t => Math.abs(t.y - zY) >= 14)
    filtered.push({ y: zY, label: formatAxis(0), isZero: true })
    return filtered.sort((a, b) => a.y - b.y)
  }
  return list
})

const barWidth = computed(() => {
  const n = Math.max(props.items.length, 1)
  return Math.max(5, Math.min(24, (plotW / n) * 0.52))
})

const points = computed(() => {
  const n = props.items.length
  const stepX = n > 1 ? plotW / (n - 1) : 0
  const labelInterval = n <= 8 ? 1 : n <= 16 ? 2 : Math.ceil(n / 7)
  return props.items.map((item, idx) => {
    const x = n === 1
      ? padL + plotW / 2
      : props.mode === 'bar'
        ? padL + (plotW / n) * (idx + 0.5)
        : padL + stepX * idx
    const y = item.value != null ? toY(item.value) : zeroY.value
    const barY = item.value != null ? Math.min(y, zeroY.value) : zeroY.value
    const barH = item.value != null ? Math.abs(zeroY.value - y) : 0
    const showXLabel = n <= 8 || idx === 0 || idx === n - 1 || idx % labelInterval === 0
    return {
      x,
      y,
      barY,
      barH,
      value: item.value,
      shortLabel: item.shortLabel ?? item.label,
      showXLabel,
      tooltipTitle: item.label,
      tooltipValue: item.formattedValue ?? (item.value == null ? '—' : `${props.unitPrefix}${item.value.toLocaleString()}`),
      tooltipSub: item.subLabel || '',
      ariaLabel: item.ariaLabel || `${item.label} ${item.formattedValue ?? item.value ?? '—'}`,
    }
  })
})

const validCoords = computed(() => points.value.filter(p => p.value != null))

const linePath = computed(() => {
  const pts = validCoords.value
  if (!pts.length) return ''
  if (pts.length === 1) return `M ${pts[0].x - 12} ${pts[0].y} L ${pts[0].x + 12} ${pts[0].y}`
  let d = `M ${pts[0].x} ${pts[0].y}`
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i]
    const p1 = pts[i + 1]
    const cx = (p0.x + p1.x) / 2
    d += ` C ${cx} ${p0.y}, ${cx} ${p1.y}, ${p1.x} ${p1.y}`
  }
  return d
})

const areaPath = computed(() => {
  const pts = validCoords.value
  if (pts.length < 2) return ''
  return `${linePath.value} L ${pts[pts.length - 1].x} ${zeroY.value} L ${pts[0].x} ${zeroY.value} Z`
})

const tooltipLeft = computed(() => {
  const pt = points.value[hovered.value]
  if (!pt) return 50
  return Math.min(84, Math.max(16, (pt.x / W) * 100))
})

function onHover(idx: number) {
  hovered.value = idx
  emit('hover', props.items[idx])
}
</script>

<style scoped>
.svg-chart {
  position: relative;
  width: 100%;
  user-select: none;
}
.svg-canvas {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}
.axis-label {
  font-size: 11px;
  fill: var(--erp-text-muted);
  font-variant-numeric: tabular-nums;
}
.axis-label.is-active {
  fill: var(--erp-text);
  font-weight: 600;
}
.hit-layer {
  position: absolute;
  top: 0;
  bottom: 0;
  display: flex;
}
.hit-col {
  flex: 1;
  min-width: 0;
  border: 0;
  padding: 0;
  margin: 0;
  background: transparent;
  cursor: pointer;
  position: relative;
}
.bar-marker {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
  pointer-events: none;
}
.chart-tooltip {
  position: absolute;
  top: 4px;
  transform: translateX(-50%);
  pointer-events: none;
  z-index: 6;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--erp-ink);
  color: var(--erp-ink-fg);
  box-shadow: var(--erp-shadow-md);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.tip-title {
  font-size: 11px;
  opacity: 0.78;
}
.tip-val {
  font-size: 12.5px;
  font-weight: 600;
}
.tip-val.is-neg {
  color: #fca5a5;
}
.chart-tooltip small {
  font-size: 11px;
  opacity: 0.78;
}
</style>
