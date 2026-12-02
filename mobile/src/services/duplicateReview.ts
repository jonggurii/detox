// Advisory only: never remove expenses or infer missing purchases.
type Item = {name?: unknown; amount?: unknown};
export type ReceiptCandidate = {roundNumber:number; fileName:string; items:Item[]; total:unknown; imageHash?:string; assetId?:string};
const amount = (v:unknown):number|null => {
 if(typeof v!=='number' && typeof v!=='string') return null;
 const s=String(v).replace(/,/g,'').trim();
 return /^\d+$/.test(s)&&Number.isSafeInteger(Number(s))?Number(s):null;
};
export function signature(items:Item[], total:unknown):string|null {
 if(!Array.isArray(items)||!items.length) return null;
 const t=amount(total); if(t===null||t<=0)return null;
 const rows:string[]=[];let sum=0;
 for(const item of items){const name=typeof item?.name==='string'?item.name.normalize('NFKC').trim().replace(/\s+/g,' ').toLowerCase():'';const a=amount(item?.amount);if(!name||a===null)return null;sum+=a;rows.push(JSON.stringify([name,a]));}
 return sum===t?JSON.stringify([t,rows.sort()]):null;
}
export function receiptWarnings(photos:ReceiptCandidate[]):string[]{
 const out:string[]=[];
 for(let i=0;i<photos.length;i++)for(let j=i+1;j<photos.length;j++){
 const a=photos[i],b=photos[j];const reasons:string[]=[];
 if((a.imageHash&&a.imageHash===b.imageHash)||(a.assetId&&a.assetId===b.assetId))reasons.push('동일 사진');
 const s=signature(a.items,a.total);if(s&&s===signature(b.items,b.total))reasons.push('전체 품목·금액·총액 일치');
 if(reasons.length)out.push(`${a.roundNumber}차 영수증 ${i+1} (${a.fileName}) ↔ ${b.roundNumber}차 영수증 ${j+1} (${b.fileName}): ${reasons.join(', ')}`);
 }return out;
}
export function evidenceReceipts(evidence:string):ReceiptCandidate[]{
 const out:ReceiptCandidate[]=[];
 if(!evidence.includes('[사용자가 사진과 대조하여 승인한 차수별 영수증 내역]'))return out;
 const headers=[...evidence.matchAll(/^\[(\d+)차 \/ 영수증 \d+ \/ ([^\n]+)\]$/gm)];
 for(let i=0;i<headers.length;i++){
 const h=headers[i];const section=evidence.slice(h.index!+h[0].length,headers[i+1]?.index??evidence.length);
 const total=/^해당 영수증 총액: (\d+)원$/m.exec(section);if(!total)continue;
 const items=[...section.slice(0,total.index).matchAll(/^- (.+): (\d+)원$/gm)].map(m=>({name:m[1],amount:m[2]}));
 const hash=/^사진 지문: ([a-f0-9]{64})$/m.exec(section)?.[1];
 const assetId=/^사진 식별자: ([^\n]+)$/m.exec(section)?.[1];
 out.push({roundNumber:Number(h[1]),fileName:h[2],items,total:total[1],imageHash:hash,assetId});
 }return out;
}
export function expenseWarnings(expenses:any[]):string[]{
 if(!Array.isArray(expenses))return [];
 const out:string[]=[];const groups=new Map<number,any[]>();
 const label=(e:any,i:number)=>`${e.round_number??'미지정'}차 ${i+1}번 결제`;
 for(let i=0;i<expenses.length;i++){
 const a=expenses[i];if(!a)continue;
 if(Number.isInteger(a.round_number)&&a.round_number>0)groups.set(a.round_number,[...(groups.get(a.round_number)||[]),a]);
 const s=signature(a.items,a.total_amount);if(!s)continue;
 for(let j=i+1;j<expenses.length;j++){const b=expenses[j];if(b&&s===signature(b.items,b.total_amount))out.push(`${label(a,i)} ↔ ${label(b,j)}: 전체 정산 항목·금액·총액 일치`);}
 }
 const rounds=[...groups.entries()];
 const roundSig=(es:any[])=>es.every(e=>signature(e.items,e.total_amount)!==null)?signature(es.flatMap(e=>e.items),es.reduce((n,e)=>n+amount(e.total_amount)!,0)):null;
 for(let i=0;i<rounds.length;i++)for(let j=i+1;j<rounds.length;j++){
 const [a,ae]=rounds[i],[b,be]=rounds[j];if(ae.length===1&&be.length===1)continue;
 const s=roundSig(ae);if(s&&s===roundSig(be))out.push(`${a}차 ↔ ${b}차: 차수 전체 정산 항목·금액·총액 일치`);
 }return out;
}
