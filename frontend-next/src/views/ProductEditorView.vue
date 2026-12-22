<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <div class="editor-page" v-loading="loading">
    <!-- Sticky Top Header & Actions -->
    <div class="editor-header">
      <div class="editor-header-left">
        <el-button size="small" :icon="ArrowLeft" @click="goBack">{{ t('返回采集箱') }}</el-button>
        <div class="editor-title-wrap">
          <strong class="editor-head-title" :title="form.title">{{ form.title || (isNewDraft ? t('新建商品') : t('未命名商品')) }}</strong>
          <el-tag :type="isNewDraft ? 'info' : isDirty ? 'warning' : 'success'" size="small" effect="light">
            {{ isNewDraft ? t('未保存草稿') : isDirty ? t('有未保存修改') : t('已同步') }}
          </el-tag>
        </div>
      </div>

      <div class="editor-header-actions">
        <span class="shortcut-tip">{{ attrLoading ? t('正在加载类目属性…') : t('Ctrl+S 暂存') }}</span>
        <el-button size="small" :disabled="attrLoading" :loading="saving" @click="saveDraft(false)">{{ t('暂存草稿') }}</el-button>
        <el-button :type="session.can('publish.submit') ? undefined : 'primary'" size="small" :disabled="attrLoading" :loading="saving" @click="saveDraft(true)">{{ t('保存并关闭') }}</el-button>
        <el-button v-if="session.can('publish.submit')" type="primary" size="small" :disabled="attrLoading" :loading="saving" @click="openPublish">{{ t('保存并上架') }}</el-button>
      </div>
    </div>

    <!-- Real-Time Preflight Readiness Bar -->
    <div class="preflight-bar" :class="{ 'is-ready': !preflightIssues.length && !attrLoading }">
      <div class="preflight-left">
        <span class="preflight-dot" :class="preflightIssues.length ? 'is-warn' : 'is-ok'" />
        <template v-if="preflightIssues.length">
          <span class="preflight-text">{{ t('发布前待完善') }} <strong>{{ preflightIssues.length }}</strong> {{ t('项：') }}</span>
          <div class="preflight-chips">
            <button
              v-for="issue in preflightIssues"
              :key="issue.id"
              type="button"
              class="preflight-chip"
              @click="jumpToIssue(issue)"
            >
              {{ issue.label }}
            </button>
          </div>
        </template>
        <span v-else-if="attrLoading" class="preflight-text">{{ t('正在加载 Ozon 类目必填属性…') }}</span>
        <span v-else class="preflight-text is-ok-text">{{ t('✓ 核心必填项已就绪，可直接保存或上架到 Ozon') }}</span>
      </div>
      <el-button
        v-if="preflightIssues.length"
        size="small"
        type="warning"
        plain
        @click="jumpToIssue(preflightIssues[0])"
      >
        {{ t('定位缺项 →') }}
      </el-button>
    </div>

    <!-- Main Tabbed Workspace -->
    <div class="editor-body">
      <el-tabs v-model="activeTab" class="editor-tabs">
        <!-- TAB 1: Basic Info -->
        <el-tab-pane name="basic">
          <template #label>
            <span class="tab-label">
              {{ t('基础信息') }}
              <span v-if="sectionMissing.basic" class="tab-badge is-err">{{ sectionMissing.basic }}</span>
            </span>
          </template>

          <div class="editor-section-card">
            <el-form label-width="115px" label-position="right" style="max-width: 960px">
              <el-form-item :label="t('Ozon 类目')" required>
                <div class="cat-selector-row" :class="{ 'erp-focus-pulse': focusedTarget === 'category' }">
                  <div class="cat-display">
                    <el-tag v-if="form.descriptionCategoryId" type="success" size="small" effect="light">{{ t('已选') }}</el-tag>
                    <el-tag v-else type="warning" size="small" effect="light">{{ t('未选') }}</el-tag>
                    <span class="cat-path-text">
                      {{ categoryLabel || t('请选择或使用 AI 自动匹配 Ozon 类目') }}
                    </span>
                  </div>
                  <el-button type="primary" plain @click="categoryDrawerVisible = true">{{ t('选择类目') }}</el-button>
                  <el-button :loading="aiMatchingCat" @click="runAiCategoryMatch">{{ t('AI 智能匹配') }}</el-button>
                </div>
              </el-form-item>

              <el-form-item :label="t('商品标题')" required>
                <div class="title-input-row" :class="{ 'erp-focus-pulse': focusedTarget === 'title' }">
                  <el-input
                    ref="titleInputRef"
                    v-model="form.title"
                    maxlength="200"
                    show-word-limit
                    :placeholder="t('填写俄语或中文商品标题（最多 200 字符）')"
                  />
                  <el-button @click="capitalizeTitle" :title="t('首字母大写')">Abc</el-button>
                  <el-button type="primary" plain @click="aiField = 'title'">
                    {{ t('AI 生成') }}
                  </el-button>
                </div>
              </el-form-item>

              <el-row :gutter="16">
                <el-col :span="12">
                  <el-form-item :label="t('型号/合并编号')">
                    <el-input v-model="form.mergeCode" :placeholder="t('同款多色合并卡片时共用同一型号名')" />
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item :label="t('商品分组')">
                    <el-input v-model="form.group" :placeholder="t('如：3C数码 / 家居日用')" />
                  </el-form-item>
                </el-col>
              </el-row>

              <el-form-item :label="t('内部备注')">
                <el-input
                  v-model="form.note"
                  type="textarea"
                  :rows="2"
                  :placeholder="t('仅内部查看，不同步到 Ozon')"
                />
              </el-form-item>
            </el-form>
          </div>
        </el-tab-pane>

        <!-- TAB 2: Category Attributes -->
        <el-tab-pane name="attributes">
          <template #label>
            <span class="tab-label">
              {{ t('产品属性') }}
              <span v-if="sectionMissing.attributes" class="tab-badge is-err">{{ sectionMissing.attributes }}</span>
              <span v-else-if="categoryAttrs.length" class="tab-badge">{{ categoryAttrs.length }}</span>
            </span>
          </template>

          <div class="editor-section-card" v-loading="attrLoading">
            <div class="attr-toolbar">
              <el-radio-group v-model="attrFilterMode" size="small">
                <el-radio-button value="all">{{ t('全部 ({count})', { count: categoryAttrs.length }) }}</el-radio-button>
                <el-radio-button value="required">{{ t('必填 ({requiredAttrCount})', { requiredAttrCount }) }}</el-radio-button>
                <el-radio-button value="missing">{{ t('仅看缺项 ({count})', { count: missingRequiredAttrs.length }) }}</el-radio-button>
              </el-radio-group>

              <div style="display: flex; gap: 8px; align-items: center">
                <el-input
                  v-model="attrSearch"
                  :placeholder="t('筛选属性名称...')"
                  clearable
                  style="width: 220px"
                />
                <el-button
                  v-if="form.descriptionCategoryId && form.typeId"
                  @click="loadAttributes(true)"
                >
                  {{ t('刷新属性与选项') }}
                </el-button>
              </div>
            </div>

            <el-empty
              v-if="!form.descriptionCategoryId"
              :description="t('请先在「基础信息」中选择 Ozon 商品类目，再填写类目属性')"
            >
              <el-button type="primary" @click="categoryDrawerVisible = true">{{ t('立即选择类目') }}</el-button>
            </el-empty>

            <el-empty v-else-if="!visibleAttrs.length" :description="t('当前筛选条件下没有属性')" :image-size="60" />

            <div v-else class="attr-groups">
              <section v-if="visibleRequiredAttrs.length" class="attr-group-box">
                <header class="attr-group-head">
                  <strong>{{ t('必填属性') }}</strong>
                  <span class="tab-badge" :class="{ 'is-err': missingRequiredAttrs.length }">{{ visibleRequiredAttrs.length }}</span>
                </header>
                <el-form label-width="175px" label-position="right" class="attr-grid">
                  <el-form-item
                    v-for="attr in visibleRequiredAttrs"
                    :key="attr.id"
                    :required="true"
                    class="attr-item-cell"
                    :class="{
                      'is-attr-missing': isAttrEmpty(attr),
                      'erp-focus-pulse': focusedTarget === `attr-${attr.id}`,
                    }"
                  >
                    <template #label>
                      <span class="attr-label-text" :title="attr.description || attr.name">
                        {{ attr.name_zh || attr.name }}
                      </span>
                    </template>
                    <el-select
                      v-if="Number(attr.dictionary_id) > 0"
                      v-model="attrValues[attr.id]"
                      :multiple="Boolean(attr.is_collection)"
                      filterable
                      remote
                      reserve-keyword
                      clearable
                      :remote-method="(q: string) => searchAttrOptions(attr, q)"
                      :loading="Boolean(attrOptionLoading[attr.id])"
                      :placeholder="t('输入关键词搜索选项')"
                      style="width: 100%"
                      @visible-change="(open: boolean) => open && ensureAttrOptions(attr)"
                      @change="markDirty"
                    >
                      <el-option
                        v-for="opt in attrOptions[attr.id] || []"
                        :key="opt.value_id"
                        :label="opt.value"
                        :value="opt.value_id"
                      />
                    </el-select>
                    <el-radio-group
                      v-else-if="attr.type === 'boolean' || attr.type === 'Boolean'"
                      v-model="attrValues[attr.id]"
                      @change="markDirty"
                    >
                      <el-radio value="true">{{ t('是 (Да)') }}</el-radio>
                      <el-radio value="false">{{ t('否 (Нет)') }}</el-radio>
                    </el-radio-group>
                    <el-input-number
                      v-else-if="['Integer', 'Decimal', 'number'].includes(attr.type)"
                      v-model="attrValues[attr.id]"
                      style="width: 100%"
                      controls-position="right"
                      @change="markDirty"
                    />
                    <el-input
                      v-else
                      v-model="attrValues[attr.id]"
                      :placeholder="attr.description ? attr.description.slice(0, 40) : t('请输入属性值')"
                      @input="markDirty"
                    />
                  </el-form-item>
                </el-form>
              </section>

              <section v-if="visibleOptionalAttrs.length" class="attr-group-box">
                <button
                  type="button"
                  class="attr-group-toggle"
                  :aria-expanded="optionalOpen || Boolean(attrSearch.trim())"
                  @click="optionalOpen = !optionalOpen"
                >
                  <strong>{{ t('选填属性') }}</strong>
                  <span class="tab-badge">{{ visibleOptionalAttrs.length }}</span>
                  <span class="toggle-caret">{{ optionalOpen || Boolean(attrSearch.trim()) ? '▾' : '▸' }}</span>
                </button>
                <el-form
                  v-if="optionalOpen || Boolean(attrSearch.trim()) || !visibleRequiredAttrs.length"
                  label-width="175px"
                  label-position="right"
                  class="attr-grid"
                >
                  <el-form-item
                    v-for="attr in visibleOptionalAttrs"
                    :key="attr.id"
                    class="attr-item-cell"
                    :class="{ 'erp-focus-pulse': focusedTarget === `attr-${attr.id}` }"
                  >
                    <template #label>
                      <span class="attr-label-text" :title="attr.description || attr.name">
                        {{ attr.name_zh || attr.name }}
                      </span>
                    </template>
                    <el-select
                      v-if="Number(attr.dictionary_id) > 0"
                      v-model="attrValues[attr.id]"
                      :multiple="Boolean(attr.is_collection)"
                      filterable
                      remote
                      reserve-keyword
                      clearable
                      :remote-method="(q: string) => searchAttrOptions(attr, q)"
                      :loading="Boolean(attrOptionLoading[attr.id])"
                      :placeholder="t('输入关键词搜索选项')"
                      style="width: 100%"
                      @visible-change="(open: boolean) => open && ensureAttrOptions(attr)"
                      @change="markDirty"
                    >
                      <el-option
                        v-for="opt in attrOptions[attr.id] || []"
                        :key="opt.value_id"
                        :label="opt.value"
                        :value="opt.value_id"
                      />
                    </el-select>
                    <el-radio-group
                      v-else-if="attr.type === 'boolean' || attr.type === 'Boolean'"
                      v-model="attrValues[attr.id]"
                      @change="markDirty"
                    >
                      <el-radio value="true">{{ t('是 (Да)') }}</el-radio>
                      <el-radio value="false">{{ t('否 (Нет)') }}</el-radio>
                    </el-radio-group>
                    <el-input-number
                      v-else-if="['Integer', 'Decimal', 'number'].includes(attr.type)"
                      v-model="attrValues[attr.id]"
                      style="width: 100%"
                      controls-position="right"
                      @change="markDirty"
                    />
                    <el-input
                      v-else
                      v-model="attrValues[attr.id]"
                      :placeholder="attr.description ? attr.description.slice(0, 40) : t('请输入属性值')"
                      @input="markDirty"
                    />
                  </el-form-item>
                </el-form>
              </section>
            </div>
          </div>
        </el-tab-pane>

        <!-- TAB 3: Description & Rich Content -->
        <el-tab-pane name="details">
          <template #label>
            <span class="tab-label">{{ t('描述与图文') }}</span>
          </template>

          <div class="editor-section-card">
            <el-form label-width="115px" style="max-width: 980px">
              <el-form-item :label="t('商品简介')">
                <div style="width: 100%">
                  <div style="display: flex; justify-content: space-between; margin-bottom: 6px">
                    <span style="font-size: 12px; color: var(--erp-text-muted)">
                      {{ t('对应 Ozon 简介（Аннотация / 4191）：建议用俄文描述，不能带 HTML 或外链，≤ 6000 字符') }}
                    </span>
                    <el-button size="small" type="primary" plain @click="aiField = 'description'">
                      {{ t('AI 生成简介') }}
                    </el-button>
                  </div>
                  <el-input
                    v-model="form.description"
                    type="textarea"
                    :rows="6"
                    maxlength="6000"
                    show-word-limit
                    :placeholder="t('填写商品核心卖点、材质、尺寸与适用场景...')"
                  />
                </div>
              </el-form-item>

              <el-form-item :label="t('搜索关键词')">
                <el-input v-model="form.keywords" type="textarea" :rows="2" maxlength="12000"
                  :placeholder="t('保存在本地草稿，供撰写标题和简介时参考')" />
              </el-form-item>

              <el-form-item :label="t('图文富内容')">
                <div style="width: 100%">
                  <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px">
                    <el-button type="primary" @click="openRichEditorDrawer">{{ t('打开可视化图文编辑器') }}</el-button>
                    <el-button @click="formatRichJson">{{ t('格式化 JSON') }}</el-button>
                    <el-tag v-if="form.richContent" type="success" size="small" effect="light">{{ t('已配置 Rich-Content') }}</el-tag>
                    <el-tag v-else type="info" size="small" effect="plain">{{ t('未配置（可选）') }}</el-tag>
                  </div>
                  <el-input
                    v-model="form.richContent"
                    type="textarea"
                    :rows="8"
                    class="mono"
                    placeholder='Ozon Rich-Content JSON（{"content": [...], "version": 0.3}）'
                  />
                </div>
              </el-form-item>
            </el-form>
          </div>
        </el-tab-pane>

        <!-- TAB 4: SKUs & Images -->
        <el-tab-pane name="skus" lazy>
          <template #label>
            <span class="tab-label">
              {{ t('SKU 与图片') }}
              <span v-if="sectionMissing.skus" class="tab-badge is-err">{{ sectionMissing.skus }}</span>
              <span v-else class="tab-badge">{{ form.skus.length }}</span>
            </span>
          </template>

          <div class="editor-section-card">
            <div class="sku-bar">
              <div style="display: flex; align-items: center; gap: 14px; flex-wrap: wrap">
                <el-checkbox v-model="autoOldPrice">{{ t('划线价跟随售价（×1.2）') }}</el-checkbox>
                <el-button type="primary" plain size="small" :icon="Plus" @click="addSkuRow">{{ t('添加一行 SKU') }}</el-button>

                <!-- Batch Fill Popover -->
                <el-popover placement="bottom-start" :width="340" trigger="click">
                  <template #reference>
                    <el-button size="small">{{ t('批量填充价格 / 库存 / 重量') }}</el-button>
                  </template>
                  <el-form label-width="76px" size="small">
                    <el-form-item :label="t('统一售价')">
                      <el-input-number v-model="batchFill.price" :min="0" :precision="2" style="width: 100%" :placeholder="t('留空不改')" />
                    </el-form-item>
                    <el-form-item :label="t('统一库存')">
                      <el-input-number v-model="batchFill.stock" :min="0" :step="1" style="width: 100%" :placeholder="t('留空不改')" />
                    </el-form-item>
                    <el-form-item :label="t('重量 (g)')">
                      <el-input-number v-model="batchFill.weight" :min="0" :step="10" style="width: 100%" :placeholder="t('留空不改')" />
                    </el-form-item>
                    <el-form-item :label="t('长×宽×高')">
                      <div style="display: flex; gap: 4px">
                        <el-input-number v-model="batchFill.length" :min="0" :controls="false" :placeholder="t('长')" />
                        <el-input-number v-model="batchFill.width" :min="0" :controls="false" :placeholder="t('宽')" />
                        <el-input-number v-model="batchFill.height" :min="0" :controls="false" :placeholder="t('高')" />
                      </div>
                    </el-form-item>
                    <div style="text-align: right">
                      <el-button type="primary" size="small" @click="applyBatchFill">{{ t('应用到全部 SKU') }}</el-button>
                    </div>
                  </el-form>
                </el-popover>
              </div>
              <span style="font-size: 12px; color: var(--erp-text-muted)">
                {{ t('点击缩略图可在右侧抽屉管理该 SKU 图片及采集素材图') }}
              </span>
            </div>

            <el-table :data="form.skus" border size="small" class="sku-sheet" style="width: 100%">
              <el-table-column :label="t('图片')" width="76" align="center" fixed="left">
                <template #default="{ row, $index }">
                  <div
                    class="sku-cover-box"
                    :class="{ 'is-empty': !skuCover(row) }"
                    @click="openSkuImageDrawer($index)"
                  >
                    <img v-if="skuCover(row)" :src="imagePreviewUrl(skuCover(row))" alt="" referrerpolicy="no-referrer" />
                    <span v-else>{{ t('+ 图') }}</span>
                    <span class="sku-img-count">{{ t('{value}张', { value: (row.images?.length || 0) }) }}</span>
                  </div>
                </template>
              </el-table-column>

              <el-table-column :label="t('规格 / 颜色')" min-width="150">
                <template #default="{ row }">
                  <el-input v-model="row.specLabel" :placeholder="t('如：黑色 / L')" @input="syncSpecLabelToCombo(row)" />
                </template>
              </el-table-column>

              <el-table-column :label="t('货号 (Offer ID)')" min-width="145">
                <template #default="{ row }">
                  <el-input v-model="row.skuCode" :placeholder="t('留空自动生成')" class="mono" />
                </template>
              </el-table-column>

              <el-table-column :label="t('货源价')" width="95">
                <template #default="{ row }">
                  <el-input-number v-model="row.sourcePrice" :min="0" :controls="false" style="width: 100%" />
                </template>
              </el-table-column>

              <el-table-column :label="t('售价 *')" width="105">
                <template #default="{ row }">
                  <el-input-number
                    v-model="row.price"
                    :min="0"
                    :precision="2"
                    :controls="false"
                    style="width: 100%"
                    :class="{ 'input-missing': !(Number(row.price) > 0) }"
                    data-field="sku-price"
                    @change="onSkuPriceChange(row)"
                  />
                </template>
              </el-table-column>

              <el-table-column :label="t('划线价')" width="100">
                <template #default="{ row }">
                  <el-input-number v-model="row.oldPrice" :min="0" :precision="2" :controls="false" style="width: 100%" />
                </template>
              </el-table-column>

              <el-table-column :label="t('预估毛利')" width="128" align="right">
                <template #default="{ row }">
                  <span
                    v-if="skuMargin(row)"
                    class="margin-pill mono"
                    :class="`tone-${skuMargin(row)!.tone}`"
                    :title="t('折合售价减货源价（未扣佣金与物流），参考汇率 1 CNY = {rate} RUB', { rate: exchangeRate })"
                  >
                    ¥{{ skuMargin(row)!.profit.toFixed(1) }} · {{ skuMargin(row)!.pct.toFixed(0) }}%
                  </span>
                  <span v-else class="margin-empty">—</span>
                </template>
              </el-table-column>

              <el-table-column :label="t('库存')" width="82">
                <template #default="{ row }">
                  <el-input-number v-model="row.stock" :placeholder="t('留空不改')" :min="0" :step="1" :controls="false" style="width: 100%" />
                </template>
              </el-table-column>

              <el-table-column :label="t('重量(g) *')" width="92">
                <template #default="{ row }">
                  <el-input-number
                    v-model="row.weight"
                    :min="0"
                    :controls="false"
                    style="width: 100%"
                    :class="{ 'input-missing': form.packageMode !== 'spu' && !(Number(row.weight) > 0) }"
                    data-field="sku-weight"
                  />
                </template>
              </el-table-column>

              <el-table-column :label="t('长 × 宽 × 高 (mm)')" width="185">
                <template #default="{ row }">
                  <div style="display: flex; gap: 3px">
                    <el-input-number v-model="row.length" :min="0" :controls="false" :placeholder="t('长')" />
                    <el-input-number v-model="row.width" :min="0" :controls="false" :placeholder="t('宽')" />
                    <el-input-number v-model="row.height" :min="0" :controls="false" :placeholder="t('高')" />
                  </div>
                </template>
              </el-table-column>

              <el-table-column :label="t('操作')" width="96" fixed="right" align="center">
                <template #default="{ $index }">
                  <el-button link type="primary" @click="duplicateSkuRow($index)">{{ t('复制') }}</el-button>
                  <el-button link type="danger" :disabled="form.skus.length <= 1" @click="removeSkuRow($index)">{{ t('删除') }}</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>

        <!-- TAB 5: More Settings -->
        <el-tab-pane name="more">
          <template #label>
            <span class="tab-label">
              {{ t('更多设置') }}
              <span v-if="sectionMissing.more" class="tab-badge is-err">{{ sectionMissing.more }}</span>
            </span>
          </template>

          <div class="editor-section-card">
            <el-form label-width="115px" style="max-width: 900px">
              <el-form-item :label="t('VAT 增值税')">
                <el-radio-group v-model="form.vatRate">
                  <el-radio value="">{{ t('豁免 (0%)') }}</el-radio>
                  <el-radio value="10">10%</el-radio>
                  <el-radio value="20">20%</el-radio>
                </el-radio-group>
              </el-form-item>

              <el-form-item :label="t('包裹重量尺寸')">
                <el-radio-group v-model="form.packageMode">
                  <el-radio value="sku">{{ t('按 SKU 分别填写（推荐）') }}</el-radio>
                  <el-radio value="spu">{{ t('按 SPU 统一填写') }}</el-radio>
                </el-radio-group>
              </el-form-item>

              <el-form-item v-if="form.packageMode === 'spu'" :label="t('统一重量尺寸')">
                <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; width: 100%">
                  <el-input-number v-model="form.weight" :min="0" :placeholder="t('重量(g)')" />
                  <el-input-number v-model="form.length" :min="0" :placeholder="t('长(mm)')" />
                  <el-input-number v-model="form.width" :min="0" :placeholder="t('宽(mm)')" />
                  <el-input-number v-model="form.height" :min="0" :placeholder="t('高(mm)')" />
                </div>
              </el-form-item>

              <el-form-item :label="t('积分评价')">
                <el-switch
                  :model-value="form.pointsForReviews === 'enable'"
                  :active-text="t('开启留评获分')"
                  :inactive-text="t('关闭')"
                  @change="(v: any) => (form.pointsForReviews = v ? 'enable' : 'disable')"
                />
              </el-form-item>

              <el-form-item :label="t('货源链接')">
                <div style="width: 100%; display: flex; flex-direction: column; gap: 8px">
                  <div v-for="(link, idx) in form.sourceLinks" :key="idx" style="display: flex; gap: 8px">
                    <el-input v-model="link.remark" :placeholder="t('备注（如 1688 主供）')" style="width: 170px" />
                    <el-input v-model="link.url" placeholder="https://..." style="flex: 1" />
                    <el-button v-if="link.url" @click="openUrl(link.url)">{{ t('打开') }}</el-button>
                    <el-button type="danger" plain :disabled="form.sourceLinks.length <= 1" @click="form.sourceLinks.splice(idx, 1)">
                      {{ t('删除') }}
                    </el-button>
                  </div>
                  <div>
                    <el-button size="small" :icon="Plus" @click="form.sourceLinks.push({ remark: '', url: '' })">
                      {{ t('新增货源链接') }}
                    </el-button>
                  </div>
                </div>
              </el-form-item>
            </el-form>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- Category Picker Drawer -->
    <CategoryDrawer v-model="categoryDrawerVisible" @select="onCategoryPicked" />

    <!-- SKU Image Manager Drawer -->
    <el-drawer v-model="imageDrawerVisible" :title="t('SKU #{value} 图片管理', { value: activeSkuIndex + 1 })" size="560px">
      <div v-if="activeSkuRow" class="img-drawer-wrap">
        <div class="img-drawer-head">
          <strong>{{ t('当前 SKU 图片 ({count} / 30)', { count: activeSkuRow.images.length }) }}</strong>
          <label class="el-button el-button--primary el-button--small" style="cursor: pointer">
            {{ t('本地上传图片') }}
            <input type="file" accept="image/*" multiple style="display: none" @change="handleUploadSkuImages" />
          </label>
        </div>

        <el-empty v-if="!activeSkuRow.images.length" :description="t('暂无图片，请从下方采集图选取或上传')" :image-size="56" />
        <div v-else class="img-grid">
          <div v-for="(url, idx) in activeSkuRow.images" :key="`${url}_${idx}`" class="img-card">
            <img :src="imagePreviewUrl(url)" alt="" referrerpolicy="no-referrer" />
            <span v-if="idx === 0" class="img-main-tag">{{ t('封面') }}</span>
            <div class="img-card-ops">
              <el-button v-if="idx > 0" link size="small" type="primary" @click="setMainImage(idx)">{{ t('设封面') }}</el-button>
              <el-button link size="small" type="danger" @click="activeSkuRow.images.splice(idx, 1)">{{ t('删') }}</el-button>
            </div>
          </div>
        </div>

        <el-divider />
        <div class="img-drawer-head">
          <strong>{{ t('商品采集素材图（点击加入该 SKU）') }}</strong>
          <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {count} 张', { count: allProductImages.length }) }}</span>
        </div>
        <div class="img-grid">
          <div
            v-for="(url, i) in allProductImages"
            :key="`pool_${i}`"
            class="img-card is-pickable"
            :class="{ 'is-picked': activeSkuRow.images.includes(url) }"
            @click="togglePoolImage(url)"
          >
            <img :src="imagePreviewUrl(url)" alt="" referrerpolicy="no-referrer" />
            <span v-if="activeSkuRow.images.includes(url)" class="img-main-tag is-picked-tag">{{ t('已选') }}</span>
          </div>
        </div>
      </div>
    </el-drawer>

    <!-- Embedded Ozon Rich Content Editor Drawer -->
    <el-drawer v-model="richDrawerVisible" destroy-on-close :title="t('Ozon 图文富内容可视化编辑器')" size="86%">
      <div style="display: flex; flex-direction: column; height: 100%; gap: 10px">
        <div style="display: flex; justify-content: flex-end; gap: 8px">
          <el-button @click="richDrawerVisible = false">{{ t('取消') }}</el-button>
          <el-button type="primary" @click="saveFromRichIframe">{{ t('应用富内容到商品') }}</el-button>
        </div>
        <iframe
          ref="richFrameRef"
          src="/api/rich_content/editor"
          style="flex: 1; width: 100%; border: 1px solid var(--erp-border); border-radius: 6px"
        />
      </div>
    </el-drawer>

    <AiDraftDialog v-if="aiField" v-model="aiLanguage" :field="aiField" :title="form.title"
      :description="form.description" @apply="applyAiField" @close="aiField = undefined" />

    <!-- Publish Store Selector Dialog -->
    <PublishCheck v-if="session.can('publish.submit') && productId" v-model="publishDialogVisible" :ids="[productId]"
      @submitted="afterPublish" />
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import AiDraftDialog from '@/components/AiDraftDialog.vue'
import { ArrowLeft, Plus } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { imagePreviewUrl } from '@/api/client'
import { useSessionStore } from '@/stores/session'
import { useAppStore } from '@/stores/app'
import CategoryDrawer from '@/components/CategoryDrawer.vue'
import PublishCheck from '@/components/PublishCheck.vue'

defineOptions({ name: 'ProductEditor' })

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()
const session = useSessionStore()

// useRoute is shared by every cached editor. Keep this tab bound to its own record.
const productId = ref(String(route.params.id || ''))
const isNewDraft = computed(() => !productId.value)
const editorPath = route.path
const active = ref(false)
let disposed = false
let attributeRequest = 0
const loading = ref(false)
const saving = ref(false)
const attrLoading = ref(false)
const aiMatchingCat = ref(false)
const activeTab = ref('basic')
const focusedTarget = ref('')
const titleInputRef = ref<any>(null)

const rawProduct = ref<any>(null)
const initialSnapshot = ref('')
const isDirty = ref(false)

const categoryDrawerVisible = ref(false)
const categoryLabel = ref('')
const categorySelection = ref<{ source: 'manual' | 'ai'; category: string }>()
const categoryAttrs = ref<any[]>([])
const attrValues = reactive<Record<number, any>>({})
const attrOptions = reactive<Record<number, Array<{ value_id: number; value: string }>>>({})
const attrOptionLoading = reactive<Record<number, boolean>>({})
const attrFilterMode = ref<'all' | 'required' | 'missing'>('all')
const attrSearch = ref('')

const autoOldPrice = ref(true)
const batchFill = reactive({
  price: undefined as number | undefined,
  stock: undefined as number | undefined,
  weight: undefined as number | undefined,
  length: undefined as number | undefined,
  width: undefined as number | undefined,
  height: undefined as number | undefined,
})

const imageDrawerVisible = ref(false)
const activeSkuIndex = ref(0)
const richDrawerVisible = ref(false)
const richFrameRef = ref<HTMLIFrameElement | null>(null)
const publishDialogVisible = ref(false)
const aiField = ref<'title' | 'description'>()
const aiLanguage = ref('ru')

const form = reactive({
  title: '',
  description: '',
  keywords: '',
  richContent: '',
  mergeCode: '',
  group: '',
  note: '',
  descriptionCategoryId: 0,
  typeId: 0,
  typeName: '',
  vatRate: '',
  packageMode: 'sku',
  weight: 0,
  length: 0,
  width: 0,
  height: 0,
  pointsForReviews: 'disable',
  images: [] as string[],
  detailImages: [] as string[],
  sourceLinks: [{ remark: '', url: '' }] as Array<{ remark: string; url: string }>,
  skus: [] as any[],
})

const SKIP_COMMON_ATTR_IDS = new Set([4191, 9048, 11254])

function isAttrEmpty(attr: any): boolean {
  const val = attrValues[attr.id]
  if (Array.isArray(val)) return val.length === 0
  return val === undefined || val === null || String(val).trim() === ''
}

const requiredAttrCount = computed(() => categoryAttrs.value.filter((a) => a.required).length)
const missingRequiredAttrs = computed(() => categoryAttrs.value.filter((a) => a.required && isAttrEmpty(a)))

const visibleAttrs = computed(() => {
  let list = categoryAttrs.value
  if (attrFilterMode.value === 'required') list = list.filter((a) => a.required)
  else if (attrFilterMode.value === 'missing') list = list.filter((a) => a.required && isAttrEmpty(a))
  const kw = attrSearch.value.trim().toLowerCase()
  if (kw) {
    list = list.filter((a) => `${a.name_zh || ''} ${a.name || ''}`.toLowerCase().includes(kw))
  }
  return list
})

const optionalOpen = ref(false)
const visibleRequiredAttrs = computed(() => visibleAttrs.value.filter((a) => a.required))
const visibleOptionalAttrs = computed(() => visibleAttrs.value.filter((a) => !a.required))

const exchangeRate = ref(12.5)
let rateLoaded = false
watch(activeTab, async (tab) => {
  if (tab !== 'skus' || rateLoaded) return
  rateLoaded = true
  try {
    const res = await erpApi.getExchangeRate()
    if (res.code === 200 && Number(res.data?.rate) > 0) exchangeRate.value = Number(res.data.rate)
  } catch {
    // Keep fallback rate silently when offline.
  }
})

function skuMargin(row: any): { profit: number; pct: number; tone: 'success' | 'warning' | 'danger' } | null {
  const price = Number(row.price)
  const cost = Number(row.sourcePrice)
  if (!(price > 0) || !(cost > 0) || !(exchangeRate.value > 0)) return null
  const revCny = price / exchangeRate.value
  const profit = revCny - cost
  const pct = (profit / revCny) * 100
  const tone = pct < 20 ? 'danger' : pct < 35 ? 'warning' : 'success'
  return { profit, pct, tone }
}

const allProductImages = computed(() => {
  const set = new Set<string>()
  form.images.forEach((u) => u && set.add(u))
  form.detailImages.forEach((u) => u && set.add(u))
  form.skus.forEach((s) => {
    if (s.image) set.add(s.image)
    ;(s.images || []).forEach((u: string) => u && set.add(u))
  })
  return Array.from(set)
})

const activeSkuRow = computed(() => form.skus[activeSkuIndex.value] || null)

function skuCover(row: any): string {
  return row.images?.[0] || row.image || form.images[0] || ''
}

// Preflight readiness issues
interface PreflightIssue {
  id: string
  tab: string
  label: string
  target: string
  action?: () => void
}

const preflightIssues = computed<PreflightIssue[]>(() => {
  const list: PreflightIssue[] = []
  if (!form.descriptionCategoryId || !form.typeId) {
    list.push({
      id: 'cat',
      tab: 'basic',
      label: t('未选类目'),
      target: 'category',
      action: () => (categoryDrawerVisible.value = true),
    })
  }
  if (!form.title.trim()) {
    list.push({ id: 'title', tab: 'basic', label: t('未填标题'), target: 'title' })
  }
  if (form.descriptionCategoryId && !attrLoading.value && missingRequiredAttrs.value.length > 0) {
    list.push({
      id: 'attrs',
      tab: 'attributes',
      label: t('缺 {count} 项必填属性', { count: missingRequiredAttrs.value.length }),
      target: `attr-${missingRequiredAttrs.value[0].id}`,
      action: () => (attrFilterMode.value = 'missing'),
    })
  }
  const noPrice = form.skus.filter((s) => !(Number(s.price) > 0)).length
  if (noPrice > 0) {
    list.push({ id: 'sku-price', tab: 'skus', label: t('{noPrice} 个 SKU 未填售价', { noPrice }), target: 'skus' })
  }
  if (form.packageMode === 'spu') {
    if (!(Number(form.weight) > 0)) {
      list.push({ id: 'spu-weight', tab: 'more', label: t('未填包裹重量'), target: 'spu-weight' })
    }
  } else {
    const noWeight = form.skus.filter((s) => !(Number(s.weight) > 0)).length
    if (noWeight > 0) {
      list.push({ id: 'sku-weight', tab: 'skus', label: t('{noWeight} 个 SKU 未填重量', { noWeight }), target: 'skus' })
    }
  }
  const noImg = form.skus.filter((s) => !skuCover(s)).length
  if (noImg > 0) {
    list.push({ id: 'sku-img', tab: 'skus', label: t('{noImg} 个 SKU 无图片', { noImg }), target: 'skus' })
  }
  return list
})

const sectionMissing = computed(() => {
  const counts = { basic: 0, attributes: 0, skus: 0, more: 0 }
  for (const i of preflightIssues.value) {
    if (i.tab === 'basic') counts.basic++
    else if (i.tab === 'attributes') counts.attributes += missingRequiredAttrs.value.length
    else if (i.tab === 'skus') counts.skus++
    else if (i.tab === 'more') counts.more++
  }
  return counts
})

function jumpToIssue(issue: PreflightIssue) {
  activeTab.value = issue.tab
  focusedTarget.value = issue.target
  if (issue.action) issue.action()
  nextTick(async () => {
    // The lazy tab mounts first. Its table creates the input rows in a subsequent Vue update.
    if (issue.tab === 'skus') await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
    if (!active.value || route.path !== editorPath || activeTab.value !== issue.tab) return
    if (issue.target === 'title') titleInputRef.value?.focus?.()
    const target = issue.id === 'sku-img' ? '.sku-cover-box.is-empty'
      : issue.tab === 'skus' ? `[data-field="${issue.id}"].input-missing input`
      : '.erp-focus-pulse'
    const field = document.querySelector<HTMLElement>(`.editor-page ${target}`)
    field?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    if (field instanceof HTMLInputElement) field.focus({ preventScroll: true })
    window.setTimeout(() => {
      if (focusedTarget.value === issue.target) focusedTarget.value = ''
    }, 1700)
  })
}

function captureSnapshot() {
  return JSON.stringify({ form, attrValues, autoOldPrice: autoOldPrice.value })
}

function markDirty() {
  isDirty.value = captureSnapshot() !== initialSnapshot.value
  appStore.updateTabMeta(editorPath, { dirty: isDirty.value })
}

watch([form, attrValues, autoOldPrice], () => {
  if (initialSnapshot.value) markDirty()
}, { deep: true })

async function loadProduct() {
  if (!productId.value) {
    rawProduct.value = { platform: 'manual' }
    form.skus = [{
      specLabel: '',
      skuCode: '',
      sourcePrice: 0,
      price: 0,
      oldPrice: 0,
      stock: undefined,
      weight: 0,
      length: 0,
      width: 0,
      height: 0,
      images: [],
      manual: true,
      combo: {},
    }]
    appStore.updateTabMeta(editorPath, { title: '新建商品', dirty: false })
    initialSnapshot.value = captureSnapshot()
    isDirty.value = false
    nextTick(() => titleInputRef.value?.focus?.())
    return
  }
  loading.value = true
  try {
    const res = await erpApi.getProduct(productId.value)
    if (disposed) return
    if (res.code !== 200 || !res.data) {
      ElMessage.error(res.msg || t('无法读取商品信息'))
      return
    }
    const p = res.data
    rawProduct.value = p
    categorySelection.value = undefined
    form.title = p.title || ''
    form.description = p.description || ''
    form.keywords = typeof p.keywords === 'string' ? p.keywords : ''
    form.richContent = typeof p.richContent === 'string' ? p.richContent : (p.richContent ? JSON.stringify(p.richContent, null, 2) : '')
    form.mergeCode = p.mergeCode || ''
    form.group = p.group || ''
    form.note = p.note || ''
    form.descriptionCategoryId = Number(p.descriptionCategoryId || p.categoryMatch?.description_category_id || 0)
    form.typeId = Number(p.typeId || p.categoryMatch?.type_id || 0)
    form.typeName = p.typeName || ''
    categoryLabel.value = p.categoryMatch?.label || p.category || ''
    form.vatRate = p.vatRate ?? ''
    form.packageMode = p.packageMode || 'sku'
    form.weight = Number(p.weight || 0)
    form.length = Number(p.length || 0)
    form.width = Number(p.width || 0)
    form.height = Number(p.height || 0)
    form.pointsForReviews = p.pointsForReviews || 'disable'
    form.images = Array.isArray(p.images) ? [...p.images] : []
    form.detailImages = Array.isArray(p.detailImages) ? [...p.detailImages] : []
    autoOldPrice.value = p.oldPriceMode !== 'manual'

    if (Array.isArray(p.sourceLinks) && p.sourceLinks.length) {
      form.sourceLinks = p.sourceLinks.map((s: any) => ({ remark: s.remark || '', url: s.url || '' }))
    } else if (p.sourceLink) {
      form.sourceLinks = [{ remark: p.sourceName || '源站链接', url: p.sourceLink }]
    } else {
      form.sourceLinks = [{ remark: '', url: '' }]
    }

    const skus = Array.isArray(p.skus) && p.skus.length
      ? p.skus
      : [{ price: p.price || 0, oldPrice: p.oldPrice || 0, stock: p.stock, weight: p.weight || 0, length: p.length || 0, width: p.width || 0, height: p.height || 0, images: [...form.images] }]

    form.skus = skus.map((s: any) => {
      const imgs = Array.isArray(s.images) && s.images.length ? [...s.images] : (s.image ? [s.image] : [])
      const comboVals = s.combo && typeof s.combo === 'object' ? Object.values(s.combo).filter(Boolean).join(' / ') : ''
      return {
        ...s,
        specLabel: comboVals || s.variantLabel || '',
        skuCode: s.skuCode || s.offerId || s.offer_id || '',
        sourcePrice: Number(s.sourcePrice || p.sourcePrice || 0),
        price: Number(s.price || 0),
        oldPrice: Number(s.oldPrice || 0),
        stock: s.stock == null || s.stock === '' ? undefined : Number(s.stock),
        weight: Number(s.weight || 0),
        length: Number(s.length || s.depth || 0),
        width: Number(s.width || 0),
        height: Number(s.height || 0),
        images: imgs,
      }
    })

    // Sync tab title to real product title
    const shortTitle = (form.title || '未命名商品').slice(0, 14)
    appStore.updateTabMeta(editorPath, { title: shortTitle, dirty: false })

    // Load category attributes if category selected
    if (form.descriptionCategoryId && form.typeId) {
      await loadAttributes(false, p.attributes || [])
    }

    initialSnapshot.value = captureSnapshot()
    isDirty.value = false
    if (route.path === editorPath && route.query.publish === '1' && session.can('publish.submit')) {
      router.replace({ path: editorPath })
      publishDialogVisible.value = true
    }
  } finally {
    loading.value = false
  }
}

async function loadAttributes(refresh = false, savedAttrs?: any[]) {
  if (!form.descriptionCategoryId || !form.typeId) return
  const request = ++attributeRequest
  attrLoading.value = true
  try {
    const res = await erpApi.getCategoryAttributes(form.descriptionCategoryId, form.typeId, refresh)
    if (disposed || request !== attributeRequest) return
    if (res.code === 200) {
      const rawList = res.data?.attributes || res.data || []
      categoryAttrs.value = rawList.filter((a: any) => !SKIP_COMMON_ATTR_IDS.has(Number(a.id)) && !a.is_aspect)
      // Backfill saved attributes
      const source = savedAttrs ?? (rawProduct.value?.attributes || [])
      for (const item of source) {
        const id = Number(item.id)
        if (!id) continue
        const meta = categoryAttrs.value.find((a) => Number(a.id) === id)
        if (!meta) continue
        if (Number(meta.dictionary_id) > 0) {
          if (meta.is_collection) {
            const ids = Array.isArray(item.dictionary_value_ids)
              ? item.dictionary_value_ids.map(Number).filter(Boolean)
              : item.dictionary_value_id
                ? [Number(item.dictionary_value_id)]
                : []
            attrValues[id] = ids
            if (ids.length) {
              ensureAttrOptions(meta, ids)
            }
          } else if (item.dictionary_value_id) {
            const vid = Number(item.dictionary_value_id)
            attrValues[id] = vid
            attrOptions[id] = [{ value_id: vid, value: item.value || String(vid) }]
          }
        } else {
          attrValues[id] = item.value ?? ''
        }
      }
    }
  } finally {
    if (request === attributeRequest) attrLoading.value = false
  }
}

async function ensureAttrOptions(attr: any, selectedIds: number[] = []) {
  if (attrOptions[attr.id]?.length > 1 && !selectedIds.length) return
  await searchAttrOptions(attr, '', selectedIds)
}

async function searchAttrOptions(attr: any, q: string, selectedIds: number[] = []) {
  if (!form.descriptionCategoryId || !form.typeId) return
  attrOptionLoading[attr.id] = true
  try {
    const res = await erpApi.getAttributeOptions({
      descriptionCategoryId: form.descriptionCategoryId,
      typeId: form.typeId,
      attributeId: Number(attr.id),
      query: q,
      pageSize: 40,
      selectedIds,
    })
    if (res.code === 200 && res.data) {
      const merged = [...(res.data.selected || []), ...(res.data.items || [])]
      const seen = new Set<number>()
      attrOptions[attr.id] = merged.filter((o: any) => {
        const id = Number(o.value_id)
        if (!id || seen.has(id)) return false
        seen.add(id)
        return true
      })
    }
  } finally {
    attrOptionLoading[attr.id] = false
  }
}

function onCategoryPicked(cat: {
  description_category_id: number; type_id: number; label: string; typeName: string; aiSourceCategory?: string
}) {
  categorySelection.value = {
    source: cat.aiSourceCategory ? 'ai' : 'manual',
    category: cat.aiSourceCategory || rawProduct.value?.categoryMatch?.sourceCategory || rawProduct.value?.category || '',
  }
  form.descriptionCategoryId = cat.description_category_id
  form.typeId = cat.type_id
  form.typeName = cat.typeName
  categoryLabel.value = cat.label
  loadAttributes(false)
}

async function runAiCategoryMatch() {
  if (aiMatchingCat.value) return
  const product = rawProduct.value
  let category = String(categorySelection.value?.category || product?.categoryMatch?.sourceCategory || product?.category || '').trim()
  if (!category) {
    const answer = await ElMessageBox.prompt(t('请输入货源类目，例如家居 > 收纳盒'), t('AI 智能匹配'), {
      inputPattern: /\S/, inputErrorMessage: t('请输入货源类目'),
    }).catch(() => null)
    if (!answer) return
    category = answer.value.trim()
  }
  aiMatchingCat.value = true
  try {
    const res = await erpApi.aiMatchCategory(category, form.description)
    if (disposed || !active.value) return
    const match = res.data
    if (res.code !== 200 || !match?.matched || !match.description_category_id || !match.type_id) {
      ElMessage.warning(t(match?.reason) || res.msg || t('未能自动匹配，请手动选择类目'))
      return
    }
    const label = match.label || match.category_name || match.type_name
    const confirmed = await ElMessageBox.confirm(
      [label, match.reason].filter(Boolean).join('\n'), t('确认使用推荐类目'), { confirmButtonText: t('应用到草稿') }
    ).catch(() => false)
    if (confirmed && !disposed && active.value) {
      onCategoryPicked({
        description_category_id: Number(match.description_category_id),
        type_id: Number(match.type_id),
        label,
        typeName: match.type_name || '',
        aiSourceCategory: category,
      })
    }
  } finally {
    aiMatchingCat.value = false
  }
}

function capitalizeTitle() {
  if (!form.title) return
  form.title = form.title.replace(/\b([a-z])/g, (c) => c.toUpperCase())
}

function applyAiField(field: 'title' | 'description', text: string) {
  form[field] = text
  ElMessage.success(t('AI 已生成内容（未自动保存，请核对后保存）'))
}

function onSkuPriceChange(row: any) {
  if (autoOldPrice.value && Number(row.price) > 0) {
    row.oldPrice = Math.ceil(Number(row.price) * 1.2)
  }
}

function syncSpecLabelToCombo(row: any) {
  if (!row.combo || typeof row.combo !== 'object') row.combo = {}
  const keys = Object.keys(row.combo)
  if (keys.length === 1) row.combo[keys[0]] = row.specLabel
  else row.variantLabel = row.specLabel
}

function addSkuRow() {
  const base = form.skus[form.skus.length - 1]
  form.skus.push({
    specLabel: '',
    skuCode: '',
    sourcePrice: base?.sourcePrice || 0,
    price: base?.price || 0,
    oldPrice: base?.oldPrice || 0,
    stock: undefined,
    weight: base?.weight || 0,
    length: base?.length || 0,
    width: base?.width || 0,
    height: base?.height || 0,
    images: [...(base?.images || [])],
    manual: true,
    combo: {},
  })
}

function duplicateSkuRow(index: number) {
  const copy = JSON.parse(JSON.stringify(form.skus[index]))
  copy.skuCode = ''
  copy.manual = true
  form.skus.splice(index + 1, 0, copy)
}

function removeSkuRow(index: number) {
  if (form.skus.length <= 1) return
  form.skus.splice(index, 1)
}

function applyBatchFill() {
  for (const row of form.skus) {
    if (batchFill.price != null) {
      row.price = batchFill.price
      onSkuPriceChange(row)
    }
    if (batchFill.stock != null) row.stock = batchFill.stock
    if (batchFill.weight != null) row.weight = batchFill.weight
    if (batchFill.length != null) row.length = batchFill.length
    if (batchFill.width != null) row.width = batchFill.width
    if (batchFill.height != null) row.height = batchFill.height
  }
  ElMessage.success(t('已批量更新 {count} 个 SKU', { count: form.skus.length }))
}

function openSkuImageDrawer(index: number) {
  activeSkuIndex.value = index
  imageDrawerVisible.value = true
}

function setMainImage(idx: number) {
  const row = activeSkuRow.value
  if (!row || idx <= 0) return
  const [img] = row.images.splice(idx, 1)
  row.images.unshift(img)
}

function togglePoolImage(url: string) {
  const row = activeSkuRow.value
  if (!row) return
  const idx = row.images.indexOf(url)
  if (idx >= 0) row.images.splice(idx, 1)
  else if (row.images.length < 30) row.images.push(url)
}

async function handleUploadSkuImages(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  const row = activeSkuRow.value
  if (!row || !files.length) return
  for (const file of files) {
    const res = await erpApi.uploadImage(file)
    if (res.code === 200 && res.data?.url) {
      row.images.push(res.data.url)
      if (!form.images.includes(res.data.url)) form.images.push(res.data.url)
    } else {
      ElMessage.error(res.msg || t('上传 {name} 失败', { name: file.name }))
    }
  }
}

function formatRichJson() {
  if (!form.richContent.trim()) return
  try {
    form.richContent = JSON.stringify(JSON.parse(form.richContent), null, 2)
  } catch {
    ElMessage.warning(t('Rich-Content JSON 格式有误，无法格式化'))
  }
}

function openRichEditorDrawer() {
  richDrawerVisible.value = true
}

function onRichMessage(ev: MessageEvent) {
  if (ev.origin !== location.origin || !active.value || !richDrawerVisible.value || ev.source !== richFrameRef.value?.contentWindow) return
  if (ev.data?.type === 'EDITOR_READY' && richFrameRef.value?.contentWindow) {
    richFrameRef.value.contentWindow.postMessage({ type: 'LOAD_JSON', json: form.richContent || '' }, location.origin)
  } else if (ev.data?.type === 'JSON_RESULT') {
    form.richContent = typeof ev.data.json === 'string' ? ev.data.json : JSON.stringify(ev.data.json, null, 2)
    richDrawerVisible.value = false
    ElMessage.success(t('已应用图文富内容'))
  }
}

function saveFromRichIframe() {
  richFrameRef.value?.contentWindow?.postMessage({ type: 'GET_JSON' }, location.origin)
}

function openUrl(url: string) {
  window.open(url, '_blank', 'noopener,noreferrer')
}

function buildPayload() {
  const base = JSON.parse(JSON.stringify(rawProduct.value || {}))
  const attrs: any[] = []
  for (const meta of categoryAttrs.value) {
    const v = attrValues[meta.id]
    if (v === undefined || v === null || v === '' || (Array.isArray(v) && !v.length)) continue
    if (Number(meta.dictionary_id) > 0) {
      if (meta.is_collection && Array.isArray(v)) {
        const labels = v.map((id) => attrOptions[meta.id]?.find((o) => o.value_id === id)?.value || String(id))
        attrs.push({ id: meta.id, name: meta.name, dictionary_value_ids: v, value: labels.join(', ') })
      } else {
        const opt = attrOptions[meta.id]?.find((o) => o.value_id === v)
        attrs.push({ id: meta.id, name: meta.name, dictionary_value_id: Number(v), value: opt?.value || String(v) })
      }
    } else {
      attrs.push({ id: meta.id, name: meta.name, value: String(v) })
    }
  }
  if (form.mergeCode.trim()) {
    attrs.push({ id: 9048, name: '型号名称', value: form.mergeCode.trim() })
  }
  if (form.description.trim()) {
    attrs.push({ id: 4191, name: '简介', value: form.description.trim() })
  }
  if (form.richContent.trim()) {
    attrs.push({ id: 11254, name: 'JSON富内容', value: form.richContent.trim() })
  }

  const firstSku = form.skus[0]
  return {
    ...base,
    store: undefined,
    storeId: undefined,
    stock: null,
    title: form.title.trim(),
    description: form.description.trim(),
    keywords: form.keywords.trim(),
    richContent: form.richContent.trim(),
    mergeCode: form.mergeCode.trim(),
    group: form.group.trim(),
    note: form.note.trim(),
    descriptionCategoryId: form.descriptionCategoryId || undefined,
    typeId: form.typeId || undefined,
    typeName: form.typeName || undefined,
    category: categoryLabel.value || base.category,
    categoryMatch: categorySelection.value ? {
      matched: true, label: categoryLabel.value, _source: categorySelection.value.source,
      sourceCategory: categorySelection.value.category,
      description_category_id: form.descriptionCategoryId, type_id: form.typeId,
    } : base.categoryMatch,
    vatRate: form.vatRate,
    packageMode: form.packageMode,
    weight: form.packageMode === 'spu' ? form.weight : (firstSku?.weight || form.weight),
    length: form.packageMode === 'spu' ? form.length : (firstSku?.length || form.length),
    width: form.packageMode === 'spu' ? form.width : (firstSku?.width || form.width),
    height: form.packageMode === 'spu' ? form.height : (firstSku?.height || form.height),
    price: firstSku?.price ?? base.price ?? 0,
    oldPrice: firstSku?.oldPrice ?? base.oldPrice ?? 0,
    oldPriceMode: autoOldPrice.value ? 'auto' : 'manual',
    pointsForReviews: form.pointsForReviews,
    sourceLinks: form.sourceLinks.filter((l) => l.remark.trim() || l.url.trim()),
    images: form.images.length ? form.images : (firstSku?.images || []),
    skus: form.skus.map((s) => ({
      ...s,
      stock: s.stock ?? null,
      image: s.images?.[0] || s.image || '',
      imagesAuthoritative: true,
    })),
    attributes: attrs,
  }
}

const draftRequest = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('')
async function saveDraft(closeAfter: boolean, openPublishAfter = false) {
  if (!active.value || route.path !== editorPath || saving.value || loading.value || attrLoading.value) return false
  if (productId.value && String(rawProduct.value?.id) !== productId.value) {
    ElMessage.error(t('商品未正确加载，请重新打开编辑页'))
    return false
  }
  saving.value = true
  try {
    const payload = buildPayload()
    const submitted = captureSnapshot()
    // Persist the whole draft in one request. Later edits must reuse the returned ID.
    const creating = !productId.value
    if (creating && !payload.title) payload.title = t('新建商品')
    const res = creating
      ? await erpApi.collectProduct({ ...payload, draftRequest, platform: 'manual', storeId: appStore.activeStore?.store_id })
      : await erpApi.updateProduct(productId.value, payload)
    if (disposed) return false
    if (res.code !== 200 || (creating && !res.data?.id)) {
      ElMessage.error(res.msg || (creating ? t('创建失败') : t('保存失败')))
      return false
    }
    if (creating) productId.value = String(res.data.id)
    rawProduct.value = res.data || payload
    initialSnapshot.value = submitted
    markDirty()
    const shortTitle = (payload.title || '未命名商品').slice(0, 14)
    appStore.updateTabMeta(editorPath, { title: shortTitle })
    const current = active.value && route.path === editorPath
    if (isDirty.value) {
      if (current) ElMessage.warning(t('保存期间有新修改，请再次保存'))
      return false
    }
    if (current) ElMessage.success(closeAfter ? t('保存成功') : t('草稿已暂存'))
    if (closeAfter && current) {
      await goBack()
    } else if (editorPath === '/collect/new') {
      const newPath = `/collect/edit/${encodeURIComponent(productId.value)}`
      appStore.replaceTabPath(editorPath, { path: newPath, name: 'ProductEditor', title: shortTitle })
      if (current) await router.replace(openPublishAfter ? { path: newPath, query: { publish: '1' } } : newPath)
    } else if (openPublishAfter && current) {
      publishDialogVisible.value = true
    }
    return true
  } finally {
    saving.value = false
  }
}

function openPublish() {
  return saveDraft(false, true)
}

function afterPublish() {
  if (active.value && route.path === editorPath) router.push('/publish')
}

async function goBack() {
  if (!await appStore.confirmClose([editorPath])) return
  appStore.closeTab(editorPath)
  router.push('/collect')
}

function onKeyDown(e: KeyboardEvent) {
  if (active.value && route.path === editorPath && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
    e.preventDefault()
    if (!e.repeat && !aiField.value && !publishDialogVisible.value) saveDraft(false)
  }
}

onMounted(loadProduct)
onActivated(() => {
  active.value = true
  window.addEventListener('keydown', onKeyDown)
  window.addEventListener('message', onRichMessage)
})

function detachEditor() {
  aiField.value = undefined
  active.value = false
  window.removeEventListener('keydown', onKeyDown)
  window.removeEventListener('message', onRichMessage)
}
onDeactivated(detachEditor)
onBeforeUnmount(() => {
  disposed = true
  detachEditor()
})
</script>

<style scoped>
.editor-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
  background: var(--erp-bg);
}

.editor-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 18px;
  background: var(--erp-surface);
  border-bottom: 1px solid var(--erp-border-light);
  flex-shrink: 0;
}

.editor-header-left,
.editor-header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.editor-header-actions { flex-wrap: wrap; }
.editor-header-actions .el-button + .el-button { margin-left: 0; }

.editor-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.editor-head-title {
  max-width: 380px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14.5px;
  font-weight: 600;
}

.shortcut-tip {
  font-size: 11.5px;
  color: var(--erp-text-muted);
}

/* Preflight Bar */
.preflight-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 18px;
  background: var(--erp-yellow-soft);
  border-bottom: 1px solid var(--erp-border);
  flex-shrink: 0;
  font-size: 12px;
}

.preflight-bar.is-ready {
  background: var(--erp-green-soft);
}

.preflight-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.preflight-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.preflight-dot.is-warn {
  background: var(--erp-yellow);
}

.preflight-dot.is-ok {
  background: var(--erp-green);
}

.preflight-text {
  color: var(--erp-text-secondary);
}

.is-ok-text {
  color: var(--erp-green);
  font-weight: 500;
}

.preflight-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preflight-chip {
  padding: 2px 9px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--erp-red) 35%, transparent);
  background: var(--erp-surface);
  color: var(--erp-red);
  font-size: 11.5px;
  cursor: pointer;
}

.preflight-chip:hover {
  background: color-mix(in srgb, var(--erp-red) 9%, var(--erp-surface));
}

.editor-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 14px 18px 18px;
}

.editor-tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  border-radius: 10px;
  box-shadow: var(--erp-shadow-xs);
  overflow: hidden;
}

/* Spreadsheet-like SKU Grid: borderless at rest, crisp focus/hover frame */
.sku-sheet :deep(.el-table__cell) {
  padding: 4px 0;
}
.sku-sheet :deep(.cell) {
  padding: 0 6px;
}
.sku-sheet :deep(.el-input__wrapper) {
  background: transparent;
  box-shadow: none;
  padding: 0 6px;
  border-radius: 5px;
}
.sku-sheet :deep(.el-input__wrapper:hover) {
  background: var(--erp-surface-subtle);
  box-shadow: 0 0 0 1px var(--erp-border) inset;
}
.sku-sheet :deep(.el-input__wrapper.is-focus) {
  background: var(--erp-surface);
  box-shadow: 0 0 0 1px var(--erp-blue) inset, 0 0 0 2px var(--erp-blue-soft);
}
.sku-sheet :deep(.el-input-number .el-input__inner) {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.editor-tabs :deep(.el-tabs__header) {
  margin: 0;
  padding: 0 16px;
  background: var(--erp-surface);
  border-bottom: 1px solid var(--erp-border-light);
}

.editor-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 18px 24px;
}

.tab-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
}

.tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  background: var(--erp-bg);
  color: var(--erp-text-muted);
}

.tab-badge.is-err {
  background: var(--erp-red);
  color: #fff;
}

.cat-selector-row,
.title-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.cat-display {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  background: var(--erp-surface-subtle);
}

.cat-path-text {
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.attr-toolbar,
.sku-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.attr-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px 24px;
}

.attr-groups {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.attr-group-box {
  border: 1px solid var(--erp-border-light);
  border-radius: 9px;
  padding: 12px 14px 4px;
  background: var(--erp-surface-subtle);
}

.attr-group-head,
.attr-group-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  font-size: 13px;
  color: var(--erp-text);
}

.attr-group-toggle {
  width: 100%;
  padding: 0 0 8px;
  margin-bottom: 4px;
  border: 0;
  background: transparent;
  cursor: pointer;
  text-align: left;
  font: inherit;
}

.toggle-caret {
  margin-left: auto;
  color: var(--erp-text-muted);
  font-size: 12px;
}

.margin-pill {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
}
.margin-pill.tone-success {
  background: var(--erp-green-soft);
  color: var(--erp-green);
}
.margin-pill.tone-warning {
  background: var(--erp-yellow-soft);
  color: var(--erp-yellow);
}
.margin-pill.tone-danger {
  background: var(--erp-red-soft);
  color: var(--erp-red);
}
.margin-empty {
  color: var(--erp-text-muted);
}

.attr-label-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.is-attr-missing :deep(.el-input__wrapper),
.is-attr-missing :deep(.el-select__wrapper),
.input-missing :deep(.el-input__wrapper) {
  box-shadow: 0 0 0 1px var(--erp-red) inset !important;
}

.sku-cover-box {
  position: relative;
  width: 50px;
  height: 50px;
  margin: 0 auto;
  border: 1px solid var(--erp-border);
  border-radius: 4px;
  overflow: hidden;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--erp-surface-subtle);
  font-size: 11px;
  color: var(--erp-text-muted);
}

.sku-cover-box.is-empty {
  border-style: dashed;
  border-color: var(--erp-red);
  color: var(--erp-red);
}

.sku-cover-box img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.sku-img-count {
  position: absolute;
  right: 0;
  bottom: 0;
  padding: 0 4px;
  font-size: 10px;
  line-height: 14px;
  background: rgba(0, 0, 0, 0.58);
  color: #fff;
  border-radius: 3px 0 0 0;
}

.img-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.img-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.img-card {
  position: relative;
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  overflow: hidden;
  background: var(--erp-surface-subtle);
}

.img-card.is-pickable {
  cursor: pointer;
}

.img-card.is-picked {
  border-color: var(--el-color-primary);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--erp-blue) 20%, transparent);
}

.img-card img {
  width: 100%;
  aspect-ratio: 1;
  object-fit: contain;
  display: block;
}

.img-main-tag {
  position: absolute;
  top: 4px;
  left: 4px;
  padding: 1px 5px;
  font-size: 10px;
  border-radius: 3px;
  background: var(--el-color-primary);
  color: #fff;
}

.img-card-ops {
  display: flex;
  justify-content: center;
  gap: 4px;
  padding: 3px;
  border-top: 1px solid var(--erp-border-light);
  background: var(--erp-surface);
}

@media (max-width: 1080px) {
  .attr-grid {
    grid-template-columns: 1fr;
  }
}
</style>
