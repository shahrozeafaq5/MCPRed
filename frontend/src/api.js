export function recordId(value){ const n=Number(value); if(!/^[1-9]\d*$/.test(String(value))||!Number.isSafeInteger(n))throw new Error('Invalid record identifier.'); return n; }
export function offsetValue(value){const n=Number(value??0);return Number.isSafeInteger(n)&&n>=0&&n<=10000?n:0;}
export class APIError extends Error { constructor(status,message){super(message);this.status=status;} }
export async function api(path,{method='GET',body,signal}={}){
 if(typeof path!=='string'||!path.startsWith('/')||path.startsWith('//'))throw new Error('Invalid API path.');
 const headers={Accept:'application/json'};let payload=body;
 if(body!==undefined&&!(body instanceof FormData)){headers['Content-Type']='application/json';payload=JSON.stringify(body);}
 let response;try{response=await fetch('/api'+path,{method,headers,body:payload,signal,cache:'no-store'});}catch(e){if(e.name==='AbortError')throw e;throw new APIError(0,'Cannot reach the local API. Check the FastAPI server and Vite proxy target.');}
 let data;try{data=await response.json();}catch{throw new APIError(response.status,response.status >= 500 ? 'The local API or proxy is unavailable. Check the backend and retry.' : 'Local API returned a non-JSON response.');}
 if(!response.ok){const detail=data?.detail;throw new APIError(response.status,typeof detail==='string'?detail:Array.isArray(detail)?detail.map(d=>`${(d.loc||[]).join('.')}: ${d.msg}`).join('; '):`HTTP ${response.status}`);}
 return data;
}
export const pageUrl=(path,offset=0,limit=20)=>`${path}?limit=${limit}&offset=${offsetValue(offset)}`;
export const fmtDate=x=>{if(!x)return '—';const d=new Date(x);return Number.isNaN(d.getTime())?String(x):d.toLocaleString();};
export const short=x=>typeof x==='string'&&x.length>18?`${x.slice(0,12)}…${x.slice(-5)}`:x??'—';

export function paginationRoute(base, key, offset) {
  const [path, query] = base.split('?');
  const params = new URLSearchParams(query);
  params.set(key, String(offsetValue(offset)));
  return path + '?' + params.toString();
}
