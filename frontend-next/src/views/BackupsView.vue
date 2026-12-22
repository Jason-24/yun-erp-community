<template>
  <section class="erp-page erp-page--scroll">
    <div class="erp-card" v-loading="busy">
      <div class="erp-toolbar">
        <strong>{{ t('数据备份与恢复') }}</strong>
        <div><el-button @click="$router.push('/jobs')">{{ t('配置定时备份') }}</el-button><el-button @click="load">{{ t('刷新') }}</el-button></div>
      </div>
      <el-alert :title="t('备份包含数据库、本地图库、上传文件及本机密钥。请单独保管外部 SECRET_KEY、云端图片和环境配置。')" type="warning" :closable="false" />
      <p>{{ t('本机目录') }}　<code>{{ directory }}</code></p>
      <p>{{ t('请在业务空闲时备份。定时备份生成普通 ZIP，默认关闭。跨设备恢复时将备份放入上方目录并刷新。') }}</p>
      <el-button type="primary" @click="start('create')">{{ t('创建备份') }}</el-button>
      <el-table :data="rows" :empty-text="t('暂无备份')" style="margin-top:18px">
        <el-table-column :label="t('创建时间')" min-width="170"><template #default="{row}">{{ displayTime(row.at) }}</template></el-table-column>
        <el-table-column prop="name" :label="t('文件')" min-width="280" />
        <el-table-column :label="t('大小')" width="116"><template #default="{row}">{{ (row.size/1048576).toFixed(2) }} MB</template></el-table-column>
        <el-table-column :label="t('保护')" width="98"><template #default="{row}">{{ row.encrypted ? t('密码加密') : t('未加密') }}</template></el-table-column>
        <el-table-column :label="t('操作')" width="180">
          <template #default="{row}">
            <el-button link type="primary" @click="start('verify',row)">{{ t('校验演练') }}</el-button>
            <el-button link type="primary" @click="start('restore',row)">{{ t('恢复副本') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="result" class="report">
        <strong>{{ result.path ? t('已恢复到独立目录') : t('临时恢复演练通过') }}</strong>
        <p>{{ t('{stores} 家店铺 · {accounts} 个账号 · {products} 件商品 · {seller_postings} 个包裹', { stores: result.counts.stores, accounts: result.counts.accounts, products: result.counts.products, seller_postings: result.counts.seller_postings }) }}</p>
        <p v-if="result.externalKey">{{ t('启用副本需要原有的外部 SECRET_KEY。') }}</p>
        <p v-if="result.path">{{ t('当前服务仍使用原数据。核对副本后停服，设置 YUN_ERP_DATA_DIR 为') }} <code>{{ result.path }}</code> {{ t('再重启。切换前请检查未完成任务和定时计划。') }}</p>
      </div>
    </div>
    <el-dialog v-model="show" :title="t(titles[action])" width="min(480px,95vw)" destroy-on-close @closed="password=''">
      <p>{{ selected?.name }}</p>
      <p v-if="action!=='create'">{{ t('在独立目录校验完整性和记录数，全程不启动任务或连接店铺。') }}{{ action==='restore' ? t('校验成功后保留副本，不覆盖原数据。') : t('完成后清理临时副本。') }}</p>
      <el-checkbox v-if="action==='create'" v-model="encrypt">{{ t('使用独立密码加密') }}</el-checkbox>
      <el-input v-if="encrypt" v-model="password" type="password" autocomplete="new-password" show-password :placeholder="t('备份密码，至少 10 个字符，请妥善保存')" />
      <template #footer><el-button @click="show=false">{{ t('取消') }}</el-button><el-button :disabled="encrypt && password.length<10" type="primary" @click="run">{{ t(titles[action]) }}</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { onActivated, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { apiRequest } from '@/api/client'
import { displayTime } from '@/composables/workbenchTime'
defineOptions({name:'Backups'})
const busy=ref(false), show=ref(false), encrypt=ref(true), password=ref(''), directory=ref('')
const titles={create:'创建备份',verify:'校验演练',restore:'恢复到新目录'}
const action=ref<keyof typeof titles>('create'), selected=ref<any>(), rows=ref<any[]>([]), result=ref<any>()
async function load() {
  const res=await apiRequest('/api/backups')
  if (res.code!==200) return ElMessage.error(res.msg)
  rows.value=res.data.rows
  directory.value=res.data.directory
}
onActivated(load)
function start(key: keyof typeof titles, row?: any) {
  action.value=key
  selected.value=row
  password.value=''
  encrypt.value=row?.encrypted ?? true
  show.value=true
}
async function run() {
  const body=JSON.stringify({name:selected.value?.name,password:encrypt.value ? password.value : ''})
  show.value=false
  result.value=undefined
  busy.value=true
  const res=await apiRequest('/api/backups'+(action.value==='create'?'':'/'+action.value), {method:'POST', body, timeout:600000})
  busy.value=false
  if (res.code!==200) return ElMessage.error(res.msg)
  if (action.value==='create') ElMessage.success(res.data.summary)
  else result.value=res.data
  load()
}
</script>
<style scoped>
p { line-height:1.7; overflow-wrap:anywhere }
.report { border-left:3px solid var(--el-color-success); padding:12px 18px; margin:20px 0 }
</style>
