import {apiBase} from './api';
export type SharedRow={key:string;from_participant:string;to_participant:string;amount:number;status:'PENDING'|'SENT'|'CONFIRMED'};
export type SharedState={token?:string;actor:string;owner:boolean;participants:string[];rows:SharedRow[];total:number;confirmed:number};
export async function sharedRequest<T>(path:string,token='',body?:unknown):Promise<T>{
 const res=await fetch(apiBase()+'/api/shared/'+path,{method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
 const data=await res.json();if(!res.ok)throw new Error(typeof data.detail==='string'?data.detail:'공유 정산 요청 실패');return data as T;
}
