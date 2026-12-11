(function attachProduct(root, factory) {
  const product = factory(root)
  if (typeof module === 'object' && module.exports) module.exports = product
  if (root) root.DCProduct = product
})(typeof window !== 'undefined' ? window : globalThis, root => {
  const Schema = root?.DCSchema || (typeof require === 'function' ? require('./schema.js') : null)
  const I18n = root?.DCI18n || (typeof require === 'function' ? require('./i18n.js') : null)
  const Progress = root?.DCProgress || (typeof require === 'function' ? require('./progress.js') : null)
  const Storage = root?.DCStorage || (typeof require === 'function' ? require('./storage.js') : null)
  const API_VERSION = 'desktop.v1'
  const PRODUCT_CACHE_VERSION = 4
  const PERSONAL_PROGRESS_VERSION = 'personal-progress-1'
  const MODES = ['STANDARD', 'RANKED', 'STREET_BRAWL']
  const STATUS_META = Object.freeze({
    OFFERED:{group:'AVAILABLE',final:false}, LOCKED:{group:'ACTIVE',final:false}, VERIFYING:{group:'ACTIVE',final:false}, REVIEW_REQUIRED:{group:'ACTIVE',final:false},
    COMPLETED:{group:'SUCCESS',final:true}, FAILED:{group:'FAILED',final:true}, SETTLED:{group:'SUCCESS',final:true}, PARTIAL:{group:'PARTIAL',final:true}, PARTIALLY_SETTLED:{group:'PARTIAL',final:true}, EXPIRED:{group:'EXPIRED',final:true}, VOID:{group:'VOID',final:true}, SKIPPED:{group:'VOID',final:true},
  })
  const ACTIVE_BOARD_STATES = new Set(['LOCKED','VERIFYING','REVIEW_REQUIRED'])
  const FINAL_BOARD_STATES = new Set(['COMPLETED','FAILED','SETTLED','PARTIAL','PARTIALLY_SETTLED','EXPIRED','VOID'])
  const ATTEMPT_PENDING_STATES = new Set(['VERIFYING','REVIEW_REQUIRED'])

  function emptyProductState(status='UNPAIRED') { return {cache_version:PRODUCT_CACHE_VERSION,api_version:API_VERSION,schema_version:null,server_features:[],status,stale:false,server_time:null,loaded_at:null,account:null,device:null,refresh:null,boards:[],active_cases:[],adaptive_profiles:{},personal_progress:{},progression:null,history:[],match_tracker:null,announcements:[],overlay_announcements:[],last_error:null,logic_fingerprints:{}} }
  function cleanArray(value){return Array.isArray(value)?value.filter(Boolean):[]}
  function finiteOrNull(value){if(value===null||value===undefined||value==='')return null;const n=Number(value);return Number.isFinite(n)?n:null}
  function requireFiniteNumber(value,path='number'){const n=Number(value);if(value===null||value===undefined||value===''||!Number.isFinite(n)){const e=new Error(`${path} must be a finite number`);e.code='TARGET_REQUIRED';throw e}return n}
  function normalizeTranslations(value){if(!value||typeof value!=='object')return null;const out={};if(typeof value.ru==='string'&&value.ru.trim())out.ru=value.ru.trim();if(typeof value.en==='string'&&value.en.trim())out.en=value.en.trim();return Object.keys(out).length?out:null}
  const PROGRESS_SOURCES = new Set(['INDEPENDENT_PROVIDER','CLIENT_ATTESTED_GEP','DEMO','LEGACY','UNKNOWN'])
  const PROGRESS_INTENTS = new Set(['PRACTICE','EXPERIMENT','RESULT','VARIETY'])
  const PROGRESS_CONFIDENCE = new Set(['COLD_START','LOW','MEDIUM','HIGH'])
  function progressNumber(value){return typeof value==='number'&&Number.isFinite(value)?value:null}
  function progressCount(value){return Number.isSafeInteger(value)&&value>=0?value:null}
  function progressMetric(value){return typeof value==='string'&&I18n?.METRICS?.has(value)?value:null}
  function progressText(value){return typeof value==='string'&&value.trim()?value.trim():null}
  function progressSource(value){return PROGRESS_SOURCES.has(value)?value:'UNKNOWN'}
  const SERVER_MATCH_STATES = new Set([
    'MATCH_ENDED', 'RECORDED', 'PROCESSING', 'PROVIDER_VERIFIED', 'REWARDED',
    'NO_CONTRACT', 'REVIEW_REQUIRED', 'FAILED',
  ])
  const LOCAL_MATCH_STATES = new Set(['DETECTED', 'SAVED', 'SENDING', 'RETRY_WAIT', 'RECORDED', 'FAILED', 'UNSUPPORTED'])
  const MATCH_REASON_CODES = new Set([
    'WAITING_FOR_PROVIDER', 'VERIFYING_CONTRACTS', 'REWARDS_PENDING', 'REWARD_DELIVERY_FAILED',
    'PROVIDER_ATTEMPTS_EXHAUSTED', 'SETTLEMENT_ATTEMPTS_EXHAUSTED', 'UNSUPPORTED_MODE', 'MATCH_NOT_SCORED', 'NO_ELIGIBLE_CONTRACT',
    'RECOVERY_AVAILABLE', 'INSUFFICIENT_TERMINAL_PROOF', 'WAITING_FOR_TERMINAL_EVENT', 'NO_VERIFIABLE_DATA',
    'ACCOUNT_REQUIRED', 'UPDATE_REQUIRED', 'RATE_LIMITED', 'SERVER_UNAVAILABLE',
    'NETWORK', 'PREREQUISITE_REJECTED', 'UPLOAD_FAILED',
  ])
  function trackerDate(value) {
    return typeof value === 'string' && Number.isFinite(Date.parse(value)) ? value : null
  }
  function trackerRequestId(value) {
    return typeof value === 'string' && /^[a-f0-9]{24}$/.test(value) ? value : null
  }
  function normalizeTrackerRow(value, server) {
    const id = String(value?.match_id || '')
    const statuses = server ? SERVER_MATCH_STATES : LOCAL_MATCH_STATES
    if (!/^\d{1,20}$/.test(id) || !statuses.has(value.status)) return null
    const result = value.contract_result
    const match = {
      match_id: id, status: value.status, server, mode: normalizeMode(value.mode),
      hero_id: progressCount(value.hero_id) > 0 ? value.hero_id : null,
      outcome: server && ['WIN', 'LOSS'].includes(value.outcome) ? value.outcome : null,
      xp: server && value.status === 'REWARDED' ? progressCount(value.xp) : null,
      can_recover: server && value.can_recover === true,
      request_id: trackerRequestId(value.request_id),
      contract_result: server && result ? {
        completed: progressCount(result.completed), failed: progressCount(result.failed),
        under_review: progressCount(result.under_review), pending: progressCount(result.pending),
      } : null,
      diagnostics: {
        status_code: MATCH_REASON_CODES.has(value.diagnostics?.status_code) ? value.diagnostics.status_code : null,
        metadata_observed_at: server ? trackerDate(value.diagnostics?.metadata_observed_at) : null,
      },
    }
    for (const key of ['detected_at', 'started_at', 'ended_at', 'observed_at', 'saved_at', 'accepted_at', 'retry_at']) {
      match[key] = trackerDate(value[key])
    }
    return match
  }
  function normalizeMatchTracker(value) {
    if (!Array.isArray(value?.items)) return null
    return {
      items: value.items.slice(0, 20).map(item => normalizeTrackerRow(item, true)).filter(Boolean),
      updated_at: trackerDate(value.updated_at), request_id: trackerRequestId(value.request_id),
    }
  }
  function matchTrackerRows(snapshot) {
    if (!snapshot.paired) return []
    const rows = new Map()
    const owner = String(snapshot.account?.steam_id64 || snapshot.product?.account?.steam_id64 || '')
    const session = snapshot.lifecycle?.session
    if (owner && owner === String(snapshot.steam_id64) && snapshot.game_running) {
      const current = normalizeTrackerRow({
        match_id: session?.match_id || snapshot.match_id,
        mode: snapshot.mode_display,
        status: snapshot.mode?.state === 'UNSUPPORTED' ? 'UNSUPPORTED' : 'DETECTED',
        detected_at: session?.started_at,
      }, false)
      if (current) rows.set(current.match_id, current)
    }
    for (const raw of cleanArray(snapshot.local_match_tracker)) {
      const local = normalizeTrackerRow(raw, false)
      if (local) rows.set(local.match_id, local)
    }
    for (const server of normalizeMatchTracker(snapshot.product?.match_tracker)?.items || []) {
      const local = rows.get(server.match_id)
      if (local) {
        server.saved_at = local.saved_at
        server.detected_at ||= local.detected_at || local.started_at
        server.ended_at ||= local.ended_at
        server.accepted_at ||= local.accepted_at
      }
      rows.set(server.match_id, server)
    }
    const time = row => Date.parse(row.ended_at || row.observed_at || row.detected_at || '') || 0
    return [...rows.values()].sort((a, b) => time(b) - time(a))
      .slice(0, 8)
  }
  function progressSources(value){return cleanArray(value).map(row=>{const count=progressCount(row?.count);return count>0?{kind:progressSource(row?.kind),count}:null}).filter(Boolean)}
  function normalizeProgressGoal(value){
    if(!value||typeof value!=='object')return null
    const optionId=progressText(value.option_id),title=normalizeTranslations(value.title_i18n),reward=progressCount(value.reward_xp)
    const conditions=cleanArray(value.conditions).map(row=>({metric:progressMetric(row?.metric),operator:row?.operator,target:progressNumber(row?.target)}))
    if(!optionId||!title||reward===null||!conditions.length||conditions.some(row=>!row.metric||!['gte','lte','eq'].includes(row.operator)||row.target===null))return null
    const basis=cleanArray(value.basis).map(row=>{const metric=progressMetric(row?.metric),n=progressCount(row?.n),median=progressNumber(row?.median),target=progressNumber(row?.target);return metric&&n>0&&median!==null&&target!==null?{metric,n,median,target,source:['median','p25','p60','p75'].includes(row.source)?row.source:null}:null}).filter(Boolean)
    return{option_id:optionId,title_i18n:title,description_i18n:normalizeTranslations(value.description_i18n),reward_xp:reward,status:STATUS_META[value.status]?value.status:null,conditions,basis,reason:normalizeTranslations(value.reason),personalized:value.personalized===true}
  }
  function normalizePersonalProgress(value,mode){
    if(!value||typeof value!=='object'||value.version!==PERSONAL_PROGRESS_VERSION||!MODES.includes(mode)||value.mode!==mode)return null
    const raw=value.debrief
    let debrief=null
    if(raw&&progressText(raw.match_id)){
      const scope=['SAME_HERO','SAME_MODE','NONE'].includes(raw.baseline_scope)?raw.baseline_scope:'NONE'
      const comparisons=cleanArray(raw.comparisons).map(row=>{
        const metric=progressMetric(row?.metric),current=progressNumber(row?.current),median=progressNumber(row?.median),delta=progressNumber(row?.delta),n=progressCount(row?.n)
        const comparable=scope!=='NONE'&&median!==null&&delta!==null&&n>0
        return metric&&current!==null?{metric,current,median:comparable?median:null,delta:comparable?delta:null,n,improved:comparable&&row.improved===true}:null
      }).filter(Boolean)
      const contracts=cleanArray(raw.contracts).map(row=>{
        const id=progressText(row?.assignment_id),title=normalizeTranslations(row?.title_i18n)
        return id&&title?{assignment_id:id,title_i18n:title,status:STATUS_META[row.status]?row.status:null,reward_granted_xp:progressCount(row.reward_granted_xp),explanation:progressText(row.explanation)}:null
      }).filter(Boolean)
      debrief={match_id:progressText(raw.match_id),hero_id:progressCount(raw.hero_id)>0?raw.hero_id:null,played_at:progressText(raw.played_at)&&Number.isFinite(Date.parse(raw.played_at))?raw.played_at:null,source:progressSource(raw.source),baseline_sample_size:progressCount(raw.baseline_sample_size),baseline_scope:scope,comparisons,contracts,xp_granted:progressCount(raw.xp_granted)}
    }
    const heroes=cleanArray(value.heroes).map(row=>{
      const heroId=progressCount(row?.hero_id),matches=progressCount(row?.matches),completed=progressCount(row?.contracts_completed)
      if(!(heroId>0)||!(matches>0)||completed===null)return null
      const records=cleanArray(row.records).map(record=>{const metric=progressMetric(record?.metric),value=progressNumber(record?.value);return metric&&value!==null?{metric,value}:null}).filter(Boolean)
      return{hero_id:heroId,matches,contracts_completed:completed,records,sources:progressSources(row.sources)}
    }).filter(Boolean)
    const board=value.board&&progressText(value.board.id)&&STATUS_META[value.board.status]?{id:progressText(value.board.id),status:value.board.status,generation:progressCount(value.board.generation)}:null
    return{version:PERSONAL_PROGRESS_VERSION,mode,intent:PROGRESS_INTENTS.has(value.intent)?value.intent:null,sample_size:progressCount(value.sample_size),minimum_sample_size:progressCount(value.minimum_sample_size),confidence:PROGRESS_CONFIDENCE.has(value.confidence)?value.confidence:null,sources:progressSources(value.sources),board,goal:normalizeProgressGoal(value.goal),alternatives:cleanArray(value.alternatives).map(normalizeProgressGoal).filter(Boolean).slice(0,2),debrief,heroes}
  }
  const ANNOUNCEMENT_SEVERITIES=new Set(['INFO','SUCCESS','WARNING','MAINTENANCE','CRITICAL','EVENT'])
  const ANNOUNCEMENT_PRESENTATIONS=new Set(['BANNER','TOAST','MODAL'])
  const ANNOUNCEMENT_EFFECTS=new Set(['NONE','FADE_SLIDE','STAMP_IN','SOFT_GLOW','SCANLINE_ONCE','CONFETTI_ONCE'])
  const ANNOUNCEMENT_DISMISS_POLICIES=new Set(['DISMISSIBLE','ACK_REQUIRED','NON_DISMISSIBLE'])
  function announcementText(value,maximum){const text=typeof value==='string'?value.trim():'';return text&&text.length<=maximum&&!/[\u0000]/.test(text)?text:null}
  function announcementUrl(value){const text=typeof value==='string'?value.trim():'';if(!text)return null;if(text.startsWith('/')&&!text.startsWith('//'))return text;try{const parsed=new URL(text);return parsed.protocol==='https:'&&parsed.hostname==='deadlock-contracts.online'&&!parsed.username&&!parsed.password?text:null}catch(_){return null}}
  function normalizeAnnouncement(value){
    if(!value||typeof value!=='object')return null
    const id=announcementText(value.id,64),title=announcementText(value.title,160),body=announcementText(value.body,2000)
    const severity=String(value.severity||'').toUpperCase(),presentation=String(value.presentation||'').toUpperCase()
    if(!id||!title||!body||!ANNOUNCEMENT_SEVERITIES.has(severity)||!ANNOUNCEMENT_PRESENTATIONS.has(presentation))return null
    const revision=Math.trunc(Number(value.revision));const priority=Math.trunc(Number(value.priority))
    const startsAt=String(value.starts_at||''),endsAt=String(value.ends_at||'')
    if(!Number.isFinite(revision)||revision<1||!Number.isFinite(priority)||priority<0||priority>100||!Number.isFinite(Date.parse(startsAt))||!Number.isFinite(Date.parse(endsAt)))return null
    const effectText=String(value.effect||'NONE').toUpperCase();const dismissText=String(value.dismiss_policy||'DISMISSIBLE').toUpperCase()
    const url=announcementUrl(value.cta?.url),label=announcementText(value.cta?.label,64)
    return{id,revision,phase:'ACTIVE',severity,presentation,effect:ANNOUNCEMENT_EFFECTS.has(effectText)?effectText:'NONE',dismiss_policy:ANNOUNCEMENT_DISMISS_POLICIES.has(dismissText)?dismissText:'DISMISSIBLE',priority,title,body,cta:url&&label?{label,url}:null,starts_at:startsAt,ends_at:endsAt,show_countdown:value.show_countdown===true}
  }
  function serverNowMs(product,clientNow=Date.now()){const server=Date.parse(product?.server_time),loaded=Date.parse(product?.loaded_at);return Number.isFinite(server)&&Number.isFinite(loaded)?server+Math.max(0,clientNow-loaded):clientNow}
  function activeAnnouncements(items,{now=Date.now(),overlay=false,limit=2}={}){return cleanArray(items).map(normalizeAnnouncement).filter(Boolean).filter(item=>Date.parse(item.starts_at)<=now&&Date.parse(item.ends_at)>now&&(!overlay||item.presentation==='BANNER')).sort((a,b)=>b.priority-a.priority).slice(0,Math.max(0,Math.trunc(limit)||0)).map(item=>overlay&&item.effect==='CONFETTI_ONCE'?{...item,effect:'NONE'}:item)}
  function normalizeMode(value){const text=String(value||'').trim().toUpperCase().replace(/[ -]+/g,'_');if(!text)return null;if(['STREET_BRAWL','STREETBRAWL','BRAWL'].includes(text))return'STREET_BRAWL';if(text==='RANKED')return'RANKED';if(['STANDARD','NORMAL','UNRANKED'].includes(text))return'STANDARD';return null}
  function normalizeGameModePayload(value){
    let parsed=value
    if(typeof parsed==='string'){const text=parsed.trim();if(text.startsWith('{')){try{parsed=JSON.parse(text)}catch(_){}}}
    if(!parsed||typeof parsed!=='object')return normalizeMode(parsed)
    const matchMode=parsed.match_mode
    const gameMode=parsed.game_mode
    const mmNum=Number(matchMode), gmNum=Number(gameMode)
    const mmNumeric=matchMode!==null&&matchMode!==undefined&&matchMode!==''&&Number.isFinite(mmNum)
    const gmNumeric=gameMode!==null&&gameMode!==undefined&&gameMode!==''&&Number.isFinite(gmNum)
    if(mmNumeric||gmNumeric){
      if(mmNum===1&&gmNum===4)return'STREET_BRAWL'
      if((mmNum===4||mmNum===8)&&gmNum===1)return'RANKED'
      if(mmNum===1&&gmNum===1)return'STANDARD'
      return null
    }
    const mm=String(matchMode??'').trim().toUpperCase().replace(/[ -]+/g,'_')
    const gm=String(gameMode??'').trim().toUpperCase().replace(/[ -]+/g,'_')
    // Deadlock GEP can keep match_mode=Unranked while game_mode identifies Street Brawl.
    // Brawl therefore has precedence over the generic Unranked match bucket.
    if([mm,gm].some(text=>['STREET_BRAWL','STREETBRAWL','BRAWL'].includes(text)||text.includes('STREET_BRAWL')||text.includes('STREETBRAWL')))return'STREET_BRAWL'
    const unranked=['UNRANKED','STANDARD'].includes(mm)
    const ranked=!unranked&&['RANKED','COMPETITIVE','CALIBRATION'].some(token=>mm.includes(token))
    const normal=!gm||['NORMAL','STANDARD'].includes(gm)
    if(ranked&&normal)return'RANKED'
    if(unranked&&normal)return'STANDARD'
    if(!mm){const direct=normalizeMode(gm);if(direct)return direct}
    return normalizeMode(gm)||normalizeMode(mm)
  }
  function normalizeModeResult(value){const raw=typeof value==='string'?value:JSON.stringify(value??'');const normalized=normalizeGameModePayload(value);if(normalized)return{value:normalized,state:'KNOWN',raw_for_diagnostics:raw};if(value===null||value===undefined||value==='')return{value:null,state:'UNKNOWN',raw_for_diagnostics:raw};return{value:null,state:'UNSUPPORTED',raw_for_diagnostics:raw}}
  function modeLabel(value,lang='en'){const normalized=normalizeMode(value);return normalized?(I18n?.t(`mode.label.${normalized}`,lang)||normalized):(I18n?.t('mode.unknown',lang)||'UNKNOWN MODE')}
  function contractTitle(option,lang='en'){return I18n?.contractTitle(option,lang) || String(option?.title_i18n?.[lang]||'UNTITLED CONTRACT')}
  function contractDescription(option,mode,lang='en'){return I18n?.renderObjective({mode:normalizeMode(mode),conditions:cleanArray(option?.conditions)},lang)||''}
  function coinRewardLabel(receipt,lang='en') {
    if(!receipt||typeof receipt!=='object')return ''
    const ru=lang==='ru',status=receipt.status
    if(status==='PENDING'||status==='RESERVED')return ru?'Монеты ожидают начисления':'Coins pending'
    if(status==='CORRECTED')return ru?'Монеты скорректированы':'Coins corrected'
    const reasons={
      DAILY_LIMIT:ru?'дневной лимит':'daily limit',
      WEEKLY_LIMIT:ru?'недельный лимит':'weekly limit',
      NO_SIGNED_POLICY:ru?'контракт без денежной политики':'contract predates coin rewards',
      NOT_COMPLETED:ru?'контракт не выполнен':'contract incomplete',
      UNTRUSTED_RESULT:ru?'результат не подтверждён':'result not eligible',
      MISSING_MATCH_TIME:ru?'нет времени матча':'match time missing',
      OUTSIDE_ATTEMPT_WINDOW:ru?'матч вне срока контракта':'outside contract window',
      RESULT_CHANGED:ru?'результат изменён':'result changed',
    }
    const reason=Object.hasOwn(reasons,receipt.reason)?reasons[receipt.reason]:''
    if(status==='DELIVERED'&&Number.isSafeInteger(receipt.amount)&&receipt.amount>=0){
      const last=receipt.amount%10,teen=receipt.amount%100>=11&&receipt.amount%100<=14
      const unit=ru?(teen?'монет':last===1?'монета':last>=2&&last<=4?'монеты':'монет'):(receipt.amount===1?'coin':'coins')
      const issued=`${receipt.amount>0?'+':''}${receipt.amount} ${unit}`
      return reason?`${issued} · ${reason}`:issued
    }
    if(status==='REJECTED'||status==='INVALIDATED'){
      const label=ru?'Монеты не начислены':'Coins not awarded'
      return reason?`${label} · ${reason}`:label
    }
    return ru?'Монеты недоступны':'Coins unavailable'
  }
  function metricLabel(metric,lang='en'){return I18n?.metricLabel(metric,lang)||String(metric||'OBJECTIVE').replace(/[._]/g,' ').toUpperCase()}
  function normalizeCondition(raw,legacy={}){const metric=String(raw?.metric??legacy.metric??'').trim();const operator=String(raw?.operator??legacy.operator??'').trim();const target=requireFiniteNumber(raw?.target??legacy.target,'condition.target');const condition={metric,operator,target,capabilities:cleanArray(raw?.capabilities).map(String)};Schema?.validateCondition(condition);return condition}
  function normalizeOption(option,mode=null){if(!option||typeof option!=='object')throw Object.assign(new Error('OPTION_INVALID'),{code:'OPTION_INVALID'});const conditions=cleanArray(option.conditions).map(c=>normalizeCondition(c,option));if(!conditions.length&&option.metric)conditions.push(normalizeCondition({},option));const normalized={id:String(option.id||'').trim(),title_key:String(option.title_key||'').trim()||null,title_i18n:normalizeTranslations(option.title_i18n),flavor_i18n:normalizeTranslations(option.flavor_i18n),game_match_mode:normalizeMode(option.game_match_mode||mode),conditions,reward_xp:Math.trunc(requireFiniteNumber(option.reward_xp,'reward_xp')),difficulty:String(option.difficulty||'FOCUSED').toUpperCase(),rarity:String(option.rarity||'COMMON').toUpperCase(),category:String(option.category||'COMBAT').toUpperCase(),selected:option.selected===true,status:String(option.status||'OFFERED').toUpperCase(),progress_current:finiteOrNull(option.progress_current),progress_target:finiteOrNull(option.progress_target),explanation:option.explanation?String(option.explanation):null,bound_match_id:option.bound_match_id==null?null:String(option.bound_match_id),generator_meta:{adaptive:option.personalization&&typeof option.personalization==='object'?option.personalization:option.generator_meta?.adaptive&&typeof option.generator_meta.adaptive==='object'?option.generator_meta.adaptive:{}},deprecated_description:option.description?String(option.description):null};Schema?.validateOption(normalized);return normalized}
  function normalizeProviderStatus(value){if(!value||typeof value!=='object')return null;const queued=cleanArray(value.queued_matches).map((item,index)=>({position:Math.max(1,Math.trunc(Number(item?.position??index+1)||index+1)),match_id:item?.match_id==null?null:String(item.match_id),captured_at:item?.captured_at?String(item.captured_at):null,state:String(item?.state||'WAITING_PREVIOUS_VERDICT').toUpperCase()})).filter(item=>item.match_id);return{phase:String(value.phase||'').toUpperCase()||null,message:value.message?String(value.message):null,match_id:value.match_id==null?null:String(value.match_id),active_match_ids:cleanArray(value.active_match_ids).map(String),next_check_at:value.next_check_at?String(value.next_check_at):null,queued_count:Math.max(queued.length,Math.max(0,Math.trunc(Number(value.queued_count||0)))),queued_matches:queued}}
  function attempts(value={}){const max=Math.max(1,Math.trunc(Number(value.max_attempts??3)||3));const used=Math.max(0,Math.min(max,Math.trunc(Number(value.attempts_used??0)||0)));const remaining=Math.max(0,Math.min(max-used,Math.trunc(Number(value.attempts_remaining??(max-used))||0)));const current=Math.max(1,Math.min(max,Math.trunc(Number(value.current_attempt??Math.min(max,used+1))||1)));return{current_attempt:current,attempts_used:used,attempts_remaining:remaining,max_attempts:max}}
  function normalizeBoard(board){const mode=normalizeMode(board?.game_match_mode);if(!board||typeof board!=='object'||!mode)throw Object.assign(new Error('BOARD_INVALID'),{code:'BOARD_INVALID'});const a=attempts(board);return{id:String(board.id||''),date:board.date?String(board.date):null,status:String(board.status||'OFFERED').toUpperCase(),game_match_mode:mode,generation:Number(board.generation||0),generator_version:String(board.generator_version||''),...a,offered_at:board.offered_at?String(board.offered_at):null,locked_at:board.locked_at?String(board.locked_at):null,expires_at:board.expires_at?String(board.expires_at):null,daily_reset_at:board.daily_reset_at?String(board.daily_reset_at):null,next_board_ready:board.next_board_ready===true,provider_status:normalizeProviderStatus(board.provider_status),options:cleanArray(board.options).map(o=>normalizeOption(o,mode))}}
  function deriveActiveCases(boards){return cleanArray(boards).filter(b=>ACTIVE_BOARD_STATES.has(b.status)).map(b=>({board_id:b.id,game_match_mode:b.game_match_mode,status:b.status,locked_at:b.locked_at,expires_at:b.expires_at,current_attempt:b.current_attempt,attempts_used:b.attempts_used,max_attempts:b.max_attempts,attempts_remaining:b.attempts_remaining,provider_status:b.provider_status,options:b.options.filter(o=>o.selected)}))}
  function normalizeCase(value,boards){if(!value||typeof value!=='object')return null;const board=cleanArray(boards).find(b=>b.id===String(value.board_id||value.id||''));const mode=normalizeMode(value.game_match_mode||board?.game_match_mode);if(!mode)return null;const a=attempts({...board,...value});return{board_id:String(value.board_id||value.id||board?.id||''),game_match_mode:mode,status:String(value.status||board?.status||'LOCKED').toUpperCase(),locked_at:value.locked_at||board?.locked_at||null,expires_at:value.expires_at||value.case_expires_at||board?.expires_at||null,...a,provider_status:normalizeProviderStatus(value.provider_status||board?.provider_status),options:cleanArray(value.options||board?.options).map(o=>normalizeOption(o,mode)).filter(o=>o.selected!==false)}}
  function normalizeAdaptiveProfile(profile,fallbackMode=null){if(!profile||typeof profile!=='object')return null;const mode=normalizeMode(profile.mode||fallbackMode);if(!mode)return null;const metrics={};for(const[metric,raw]of Object.entries(profile.metrics||{})){if(!raw||typeof raw!=='object')continue;metrics[String(metric)]={n:Math.max(0,finiteOrNull(raw.n)??0),median:finiteOrNull(raw.median),p25:finiteOrNull(raw.p25),p60:finiteOrNull(raw.p60),p75:finiteOrNull(raw.p75),best:finiteOrNull(raw.best)}}return{version:String(profile.version||''),mode,sample_size:Math.max(0,finiteOrNull(profile.sample_size)??0),confidence:String(profile.confidence||'COLD_START').toUpperCase(),metrics}}
  function normalizeEvaluation(value){if(!value||typeof value!=='object')return null;return{id:String(value.id||''),status:String(value.status||'').toUpperCase(),revision:Number(value.revision||0),match_id:value.match_id==null?null:String(value.match_id),match_started_at:value.match_started_at?String(value.match_started_at):null,match_ended_at:value.match_ended_at?String(value.match_ended_at):null,evidence_level:value.evidence_level?String(value.evidence_level):null,evaluator_version:value.evaluator_version?String(value.evaluator_version):null,progress_current:finiteOrNull(value.progress_current),progress_target:finiteOrNull(value.progress_target),score:finiteOrNull(value.score),explanation:value.explanation?String(value.explanation):null,created_at:value.created_at?String(value.created_at):null}}
  function normalizeHistoryItem(item){if(!item||typeof item!=='object')return null;return{...item,assignment_id:String(item.assignment_id||''),board_id:String(item.board_id||''),game_match_mode:normalizeMode(item.game_match_mode),board_status:String(item.board_status||'').toUpperCase(),status:String(item.status||'').toUpperCase(),title_key:String(item.title_key||'').trim()||null,title_i18n:normalizeTranslations(item.title_i18n),conditions:cleanArray(item.conditions).map(c=>normalizeCondition(c,item)),reward_xp:Number(item.reward_xp||0),reward_granted_xp:Number(item.reward_granted_xp||0),reward_granted_at:item.reward_granted_at?String(item.reward_granted_at):null,...attempts(item),progress_current:finiteOrNull(item.progress_current),progress_target:finiteOrNull(item.progress_target),match_id:item.match_id==null?null:String(item.match_id),match_started_at:item.match_started_at?String(item.match_started_at):null,match_ended_at:item.match_ended_at?String(item.match_ended_at):null,last_attempt_match_id:item.last_attempt_match_id==null?null:String(item.last_attempt_match_id),latest_evaluation:normalizeEvaluation(item.latest_evaluation),locked_at:item.locked_at?String(item.locked_at):null,settled_at:item.settled_at?String(item.settled_at):null}}
  function optionLogicFingerprint(option){const canonical={id:option.id,mode:option.game_match_mode,conditions:option.conditions.map(c=>({metric:c.metric,operator:c.operator,target:c.target})),reward_xp:option.reward_xp};return Storage?.checksum?Storage.checksum(canonical):JSON.stringify(canonical)}
  function normalizeBootstrap(payload,loadedAt=new Date().toISOString()){(Schema?.validateBootstrap || Schema?.validateBootstrapV2)?.(payload);const boards=cleanArray(payload.boards).map(normalizeBoard);const supplied=cleanArray(payload.active_cases).map(x=>normalizeCase(x,boards)).filter(Boolean);const history=cleanArray(payload.history?.items).map(normalizeHistoryItem).filter(Boolean);const announcements=cleanArray(payload.announcements).map(normalizeAnnouncement).filter(Boolean);const overlayAnnouncements=cleanArray(payload.overlay_announcements).map(normalizeAnnouncement).filter(Boolean);const adaptive={};for(const mode of MODES){const p=normalizeAdaptiveProfile(payload.adaptive_profiles?.[mode],mode);if(p)adaptive[mode]=p}const personal={};if(cleanArray(payload.desktop_features).includes('personal_progress_v1'))for(const mode of MODES){const value=normalizePersonalProgress(payload.personal_progress?.[mode],mode);if(value)personal[mode]=value}const fingerprints={};for(const board of boards)for(const option of board.options)fingerprints[option.id]=optionLogicFingerprint(option);return{cache_version:PRODUCT_CACHE_VERSION,api_version:payload.api_version,schema_version:payload.schema_version,server_features:cleanArray(payload.desktop_features).map(String),status:'ONLINE',stale:false,server_time:String(payload.server_time),loaded_at:loadedAt,account:payload.account&&typeof payload.account==='object'?{...payload.account}:null,device:payload.device&&typeof payload.device==='object'?{...payload.device}:null,refresh:payload.refresh&&typeof payload.refresh==='object'?{...payload.refresh}:null,boards,active_cases:supplied.length?supplied:deriveActiveCases(boards),adaptive_profiles:adaptive,personal_progress:personal,progression:payload.progression&&typeof payload.progression==='object'?{...payload.progression}:null,history,match_tracker:normalizeMatchTracker(payload.match_tracker),announcements,overlay_announcements:overlayAnnouncements,last_error:null,logic_fingerprints:fingerprints}}
  function boardForMode(product,mode){const n=normalizeMode(mode);return n?cleanArray(product?.boards).find(b=>b.game_match_mode===n)||null:null}
  function activeCaseFor(product,mode){const n=normalizeMode(mode);if(!n)return null;return cleanArray(product?.active_cases).find(item=>item.game_match_mode===n)||null}
  function selectedContracts(activeCase){return cleanArray(activeCase?.options).filter(o=>o?.selected!==false).slice(0,3)}
  function adaptiveProfileFor(product,mode){const n=normalizeMode(mode);return n?product?.adaptive_profiles?.[n]||null:null}
  function personalProgressFor(product,mode){const n=normalizeMode(mode);if(!n||product?.status!=='ONLINE'||product.stale||!product.server_features?.includes('personal_progress_v1'))return null;const value=product.personal_progress?.[n];return value?.version===PERSONAL_PROGRESS_VERSION&&value.mode===n?value:null}
  function profileMetric(profile,metric){return profile?.metrics?.[String(metric||'')]||null}
  function metricKey(metric){return{'player.kills':'kills','player.deaths':'deaths','player.assists':'assists','player.hero_damage':'hero_damage','player.object_damage':'object_damage','player.healing':'healing','player.scoreboard_healing':'healing','player.net_worth.final':'souls','match.duration_s':'match_clock_s'}[String(metric||'')]||null}
  function liveMetricValue(condition,snapshot){const metric=String(condition?.metric||'');const evidence=snapshot?.evidence||{};if(metric==='player.kda'){const k=Number(evidence.kills),a=Number(evidence.assists),d=Number(evidence.deaths);if(![k,a,d].every(Number.isFinite))return null;return Math.round(((k+a)/Math.max(1,d))*100)/100}if(metric==='match.win')return null;const key=metricKey(metric);const raw=key==='match_clock_s'?snapshot?.match_clock_s:evidence[key];if(raw===null||raw===undefined||raw==='')return null;const n=Number(raw);return Number.isFinite(n)?n:null}
  function conditionProgress(condition,snapshot,context={}){return Progress.evaluate(condition,liveMetricValue(condition,snapshot),context)}
  function attemptMatchId(item){return item?.last_attempt_match_id||item?.match_id||item?.latest_evaluation?.match_id||null}
  function attemptStatus(item){const id=attemptMatchId(item);if(!id)return String(item?.status||'').toUpperCase();const current=item?.match_id!=null&&String(item.match_id)===String(id);if(current&&ATTEMPT_PENDING_STATES.has(String(item?.status||'').toUpperCase()))return String(item.status).toUpperCase();const ev=item?.latest_evaluation;if(ev?.match_id!=null&&String(ev.match_id)===String(id)&&ev.status)return String(ev.status).toUpperCase();return String(item?.status||'').toUpperCase()}
  function attemptTimestamp(item){const id=attemptMatchId(item);const current=item?.match_id!=null&&String(item.match_id)===String(id);const ev=item?.latest_evaluation;const matches=ev?.match_id!=null&&String(ev.match_id)===String(id);return(current&&(item.match_ended_at||item.match_started_at))||(matches&&(ev.match_ended_at||ev.match_started_at||ev.created_at))||item?.settled_at||item?.reward_granted_at||item?.locked_at||null}
  function verdictGroups(history){const groups=new Map();for(const item of cleanArray(history)){const matchId=attemptMatchId(item);if(!matchId)continue;const key=String(matchId);if(!groups.has(key))groups.set(key,{match_id:key,game_match_mode:normalizeMode(item.game_match_mode),at:attemptTimestamp(item),items:[],reward_granted_xp:0});const group=groups.get(key);const status=attemptStatus(item);group.items.push({...item,attempt_status:status});group.reward_granted_xp+=Number(item.reward_granted_xp||0);const ts=attemptTimestamp(item);if(ts&&(!group.at||Date.parse(ts)>Date.parse(group.at)))group.at=ts}return[...groups.values()].map(group=>{const statuses=group.items.map(i=>i.attempt_status);const metas=statuses.map(s=>STATUS_META[s]||{group:'UNKNOWN'});let status='LOCKED';if(metas.some(m=>m.group==='ACTIVE'))status=statuses.includes('VERIFYING')?'VERIFYING':'REVIEW_REQUIRED';else if(metas.every(m=>m.group==='SUCCESS'))status='COMPLETED';else if(metas.every(m=>m.group==='FAILED'))status='FAILED';else if(metas.some(m=>m.group==='SUCCESS'||m.group==='PARTIAL')&&metas.some(m=>m.group==='FAILED'||m.group==='PARTIAL'))status='PARTIAL';else if(metas.some(m=>m.group==='VOID'))status='VOID';else if(metas.some(m=>m.group==='EXPIRED'))status='EXPIRED';return{...group,status,counts:{completed:metas.filter(m=>m.group==='SUCCESS').length,failed:metas.filter(m=>m.group==='FAILED').length,partial:metas.filter(m=>m.group==='PARTIAL').length,verifying:statuses.filter(s=>s==='VERIFYING').length,review:statuses.filter(s=>s==='REVIEW_REQUIRED').length,active:statuses.filter(s=>s==='LOCKED').length}}}).sort((a,b)=>(Date.parse(b.at||0)-Date.parse(a.at||0))||Number(b.match_id)-Number(a.match_id))}
  function latestVerdictGroup(history){return verdictGroups(history)[0]||null}
  function isFinalBoard(board){return FINAL_BOARD_STATES.has(String(board?.status||'').toUpperCase())}
  return{API_VERSION,PRODUCT_CACHE_VERSION,MODES,STATUS_META,ACTIVE_BOARD_STATES,FINAL_BOARD_STATES,emptyProductState,normalizeMode,normalizeGameModePayload,normalizeModeResult,modeLabel,contractTitle,contractDescription,coinRewardLabel,normalizeBootstrap,matchTrackerRows,normalizeAnnouncement,activeAnnouncements,serverNowMs,normalizeOption,normalizeBoard,normalizeAdaptiveProfile,normalizeHistoryItem,deriveActiveCases,boardForMode,activeCaseFor,selectedContracts,adaptiveProfileFor,personalProgressFor,profileMetric,metricKey,metricLabel,liveMetricValue,conditionProgress,attemptMatchId,attemptStatus,attemptTimestamp,verdictGroups,latestVerdictGroup,isFinalBoard,optionLogicFingerprint,requireFiniteNumber,normalizeTranslations}
})
