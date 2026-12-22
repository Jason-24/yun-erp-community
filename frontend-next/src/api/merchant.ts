import { apiRequest } from './client'
import { ElMessage } from 'element-plus'
import { t } from '@/i18n'

export async function submit(section:string, data:Record<string,unknown>) {
  const res = await apiRequest('/api/merchant/'+section,{method:'POST',body:JSON.stringify(data),timeout:240000})
  if(res.code!==200) {
    ElMessage.error(res.msg)
    return undefined
  }
  return res.data ?? {}
}

export async function downloadSheet(path:string, filename:string, payload?:unknown) {
  try {
    const response=await fetch(path,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{})
    if(!response.ok || !response.headers.get('Content-Disposition')) throw new Error()
    const url=URL.createObjectURL(await response.blob())
    const link=document.createElement('a')
    link.href=url
    link.download=filename+'.xlsx'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),30000)
  } catch {
    ElMessage.error(t('导出失败'))
  }
}
