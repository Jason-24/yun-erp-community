<template>
  <el-button @click="open">{{ t('商品工具') }}</el-button>
  <el-dialog v-model="visible" append-to-body :title="t('商品工具')+' · '+t('已选')+' '+ids.length" width="min(740px,96vw)" :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy">
    <el-form :disabled="busy" label-position="top">
      <el-tabs v-model="tab">
        <el-tab-pane label="Excel" name="excel"/>
        <el-tab-pane :label="t('复制与铺货')" name="copy" :disabled="!ids.length"/>
        <el-tab-pane :label="t('批量修改属性')" name="attributes" :disabled="!ids.length"/>
        <el-tab-pane :label="t('批量 AI')" name="ai" :disabled="!ids.length"/>
      </el-tabs>
      <el-form-item v-if="['excel','copy'].includes(tab)" :label="t('目标店铺')">
        <el-select v-model="target" :placeholder="t('请选择目标店铺')">
          <el-option v-for="s in app.stores" :key="s.id" :value="String(s.id)" :label="s.alias+' · '+s.currency"/>
        </el-select>
      </el-form-item>
      <template v-if="tab==='excel'">
        <p>{{ t('每行一个 SKU，同组同标题合并为商品。导入新增草稿，不覆盖现有商品。库存留空不改。') }}</p>
        <el-button @click="downloadSheet('/api/merchant/drafts/template','template')">{{ t('下载模板') }}</el-button>
        <el-button :disabled="!target" type="primary" @click="file?.click()">{{ t('导入 Excel') }}</el-button>
        <el-button :disabled="!ids.length" @click="downloadSheet('/api/merchant/drafts/batch','products',{ids,action:'export'})">{{ t('导出所选') }}</el-button>
        <input type="file" hidden accept=".xlsx" ref="file" @change="importSheet"/>
      </template>
      <template v-if="tab==='copy'">
        <p>{{ t('复制后清空库存。请复核目标店铺币种、售价与货号，再通过上架检查提交。') }}</p>
        <el-button :disabled="!target" type="primary" @click="write('copy')">{{ t('复制为新草稿') }}</el-button>
      </template>
      <template v-if="tab==='attributes'">
        <el-form-item :label="t('非字典属性 ID')"><el-input v-model="attribute" /></el-form-item>
        <el-form-item :label="t('属性值')"><el-input v-model="value"/></el-form-item>
        <el-button type="primary" :disabled="!attribute||!value" @click="write('attributes')">{{ t('批量修改属性') }}</el-button>
      </template>
      <template v-if="tab==='ai'">
        <p>{{ t('按所选商品依次发送给模型，可能产生费用。俄文建议需确认后写入草稿。') }}</p>
        <el-checkbox-group v-model="fields"><el-checkbox v-for="(name,k) in options" :key="k" :value="k">{{ t(name) }}</el-checkbox></el-checkbox-group>
        <el-button :disabled="!fields.length" :loading="busy" @click="generate">{{ t('生成建议') }} {{ progress }}</el-button>
        <el-button type="primary" :disabled="!Object.keys(drafts).length" @click="write('apply')">{{ t('应用到草稿') }}</el-button>
        <article v-for="(item,id) in drafts" :key="id">
          <strong>{{ id }}</strong>
          <el-button link type="danger" @click="delete drafts[id]">{{ t('移除') }}</el-button>
          <div v-for="(label,k) in options" :key="k">
            <el-form-item v-if="typeof item[k]==='string'" :label="t(label)">
              <el-input v-model="item[k]" type="textarea" autosize/>
              <el-button link @click="delete item[k]">{{ t('移除') }}</el-button>
            </el-form-item>
          </div>
          <el-form-item v-for="(_,key) in item.translations" :key="key" :label="'ID '+key"><el-input v-model="item.translations[key]"/></el-form-item>
        </article>
      </template>
    </el-form>
    <el-button v-if="busy && tab==='ai'" @click="stop=true">{{ t('处理完当前商品后停止') }}</el-button>
  </el-dialog>
</template>
<script setup lang="ts">
import {ref} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import {t} from '@/i18n'
import {submit,downloadSheet} from '@/api/merchant'
import {apiRequest} from '@/api/client'
import {useAppStore} from '@/stores/app'
const props=defineProps<{ids:string[]}>(),emit=defineEmits(['saved']),app=useAppStore()
const visible=ref(false), tab=ref('excel'),target=ref(''),busy=ref(false),file=ref<HTMLInputElement>()
const ids=ref<string[]>([]),attribute=ref(''),value=ref(''),progress=ref(''),stop=ref(false)
const options={title:'标题',description:'描述',keywords:'关键词',attributes:'翻译文本属性'}
const fields=ref(['title']),drafts=ref<Record<string,any>>({})
function open(){
  ids.value=props.ids.slice()
  target.value=app.activeStorePk||''
  tab.value='excel';visible.value=true;drafts.value={};progress.value=''
}
function done(){visible.value=false;ElMessage.success(t('保存成功'));emit('saved')}
async function importSheet(){
  const blob=file.value?.files?.[0]
  if(!blob||!file.value)return
  file.value.value=''
  const body=new FormData()
  body.append('file',blob);body.append('storeId',target.value)
  busy.value=true
  try{
    const url='/api/merchant/drafts/import'
    const check=await apiRequest(url,{method:'POST',body})
    if(check.code!==200)return ElMessage.error(check.msg)
    if(!await ElMessageBox.confirm(check.data.products+' '+t('商品')+' · '+check.data.count+' SKU',t('导入 Excel')).catch(()=>false))return
    body.append('commit','1')
    const res=await apiRequest(url,{method:'POST',body})
    if(res.code!==200)return ElMessage.error(res.msg)
    done()
  }finally{busy.value=false}
}
async function write(action:string){
  const selected=action==='apply'?Object.keys(drafts.value):ids.value
  if(!await ElMessageBox.confirm(t('确认保存所选商品？')+' × '+selected.length,t('商品工具')).catch(()=>false))return
  busy.value=true
  const ok=await submit('drafts/batch',{action,ids:selected,target:target.value,attribute:attribute.value,value:value.value,drafts:drafts.value})
  busy.value=false
  if(ok)done()
}
async function generate(){
  stop.value=false;busy.value=true;drafts.value={}
  try{
    for(const [index,id] of ids.value.entries()){
      if(stop.value)break
      progress.value=(index+1)+' / '+ids.value.length
      const r=await submit('drafts/batch',{action:'ai',ids:[id],fields:fields.value})
      if(r)drafts.value[id]=r
      else break
    }
  }finally{busy.value=false}
}
</script>
<style scoped>
article{padding:14px 0;border-top:1px solid var(--el-border-color);margin-top:14px}
p{line-height:1.7;color:var(--erp-text-secondary)}
.el-checkbox-group{margin-bottom:14px}
</style>
