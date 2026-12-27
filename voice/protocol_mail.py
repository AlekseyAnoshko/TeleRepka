"""Isolated TeleRepka protocol export action. No voice autostart or SMTP test mail."""
import base64
import hashlib
import hmac
import io
import json
import os
import re
import smtplib
import ssl
import time
import urllib.parse
import urllib.request
import zipfile
from email.message import EmailMessage

SMTP_HOST = os.environ.get("TELEREPKA_SMTP_HOST", "")
SMTP_PORT = 25
SENDER = os.environ.get("TELEREPKA_SMTP_SENDER", "")
RECIPIENT = os.environ.get("TELEREPKA_SMTP_RECIPIENT", "")
BASE = "https://cloud-b.istu.edu/aux/"
MAX_DOC = 10 * 1024 * 1024
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

def is_export_command(text):
    normalized = re.sub(r"[^а-яё\s]", " ", text.lower()).replace("ё","е")
    normalized = " ".join(normalized.split())
    for prefix in ("телерепка ", "теле репка "):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
            break
    return normalized in {"выгрузить протокол","выгрузи протокол"}

def meeting_id(url):
    p = urllib.parse.urlsplit(url)
    match = re.fullmatch(r"meeting/([A-Za-z0-9_-]{1,100})", p.fragment)
    if p.scheme != "https" or p.netloc != "cloud-b.istu.edu" or p.path != "/aux/" or p.query or not match:
        raise ValueError("Откройте нужное совещание в AUX.")
    return match.group(1)

def validate_docx(raw):
    if not raw or len(raw)>MAX_DOC:
        raise ValueError("Размер DOCX недопустим.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = set(z.namelist())
            if not {"[Content_Types].xml","word/document.xml"}.issubset(names):
                raise ValueError("Ответ не является DOCX.")
            if "word/vbaProject.bin" in names:
                raise ValueError("Документ с макросами не допускается.")
    except zipfile.BadZipFile as e:
        raise ValueError("Ответ не является DOCX.") from e

def fetch_current_protocol():
    # Use the already-authorized AUX page. Do not copy or print cookies.
    import websocket
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:9222/json",timeout=3) as reply:
        pages=[x for x in json.load(reply) if x.get("type")=="page"]
    if len(pages)!=1:
        raise ValueError("Откройте одно нужное совещание в киоске.")
    tab=pages[0]
    mid=meeting_id(tab.get("url",""))
    expected=BASE+"#meeting/"+mid
    target=BASE+"api/meetings/"+mid+"/docx"
    ws_url=tab.get("webSocketDebuggerUrl","")
    u=urllib.parse.urlsplit(ws_url)
    if u.scheme!="ws" or u.hostname!="127.0.0.1" or u.port!=9222 or not u.path.startswith("/devtools/page/"):
        raise ValueError("Не удалось определить локальную вкладку AUX.")
    expr="""(async()=>{
      const page=EXPECTED, target=TARGET, limit=LIMIT;
      if(location.href!==page) return {error:"Выбранное совещание изменилось"};
      if(![...document.querySelectorAll("a[href]")].some(a=>a.href===target))
        return {error:"Протокол ещё не сформирован или недоступен"};
      const r=await fetch(target,{credentials:"same-origin",redirect:"error",cache:"no-store"});
      if(!r.ok||r.url!==target) return {error:"DOCX недоступен: HTTP "+r.status};
      const mime=(r.headers.get("content-type")||"").split(";")[0].trim().toLowerCase();
      if(!["application/vnd.openxmlformats-officedocument.wordprocessingml.document","application/octet-stream"].includes(mime)) return {error:"Некорректный формат ответа AUX"};
      if(!r.body) return {error:"Пустой ответ"};
      const reader=r.body.getReader(), chunks=[];
      let size=0;
      while(true){const {done,value}=await reader.read(); if(done)break;
        size+=value.length;if(size>limit){await reader.cancel();return {error:"Файл слишком большой"};} chunks.push(value);}
      if(location.href!==page) return {error:"Выбранное совещание изменилось"};
      const result=new Uint8Array(size);let offset=0;
      for(const chunk of chunks){result.set(chunk,offset);offset+=chunk.length;}
      let encoded=""; for(let i=0;i<result.length;i+=0x4000)
        encoded+=String.fromCharCode(...result.subarray(i,i+0x4000));
      return {data:btoa(encoded)};
    })()""".replace("EXPECTED",json.dumps(expected)).replace("TARGET",json.dumps(target)).replace("LIMIT",str(MAX_DOC))
    ws=websocket.create_connection(ws_url,timeout=25)
    try:
        ws.send(json.dumps({"id":1,"method":"Runtime.evaluate","params":{"expression":expr,"awaitPromise":True,"returnByValue":True}}))
        deadline=time.monotonic()+25
        while True:
            left=deadline-time.monotonic()
            if left<=0: raise TimeoutError("AUX не ответил.")
            ws.settimeout(left)
            result=json.loads(ws.recv())
            if result.get("id")==1: break
        if result.get("error") or result.get("result",{}).get("exceptionDetails"):
            raise ValueError("Не удалось получить DOCX из AUX.")
        value=result.get("result",{}).get("result",{}).get("value",{})
        if value.get("error"): raise ValueError(value["error"])
        raw=base64.b64decode(value["data"],validate=True)
        validate_docx(raw)
        return mid,raw
    finally:
        ws.close()

def validate_mail_config():
    if not re.fullmatch(r"[A-Za-z0-9.-]+", SMTP_HOST):
        raise ValueError("SMTP-сервер не настроен.")
    for address in (SENDER, RECIPIENT):
        if not re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+", address):
            raise ValueError("SMTP-адрес не настроен.")

def build_message(mid,raw):
    validate_mail_config()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",mid): raise ValueError("Некорректный ID совещания.")
    validate_docx(raw)
    msg=EmailMessage()
    msg["From"]=SENDER
    msg["To"]=RECIPIENT
    msg["Subject"]="Протокол совещания — Телерепка"
    msg.set_content("Во вложении сформированный в AUX протокол выбранного совещания.")
    maintype,subtype=MIME.split("/",1)
    msg.add_attachment(raw,maintype=maintype,subtype=subtype,filename=f"protocol-{mid}.docx")
    return msg

def send_message(msg):
    validate_mail_config()
    # The optional pin MUST be independently verified by the mail administrator.
    # No plaintext fallback, no SMTP AUTH. Never log the DOCX or session.
    pin=os.environ.get("TELEREPKA_SMTP_PIN_SHA256","").replace(":","").lower()
    if pin and not re.fullmatch(r"[0-9a-f]{64}",pin):
        raise ValueError("Некорректный отпечаток SMTP.")
    with smtplib.SMTP(SMTP_HOST,SMTP_PORT,timeout=30) as s:
        s.ehlo()
        if not s.has_extn("starttls"): raise RuntimeError("SMTP не поддерживает STARTTLS.")
        if pin:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_NONE
            s.starttls(context=ctx)
            got=hashlib.sha256(s.sock.getpeercert(binary_form=True)).hexdigest()
            if not hmac.compare_digest(got,pin): raise ssl.SSLError("Отпечаток SMTP не совпадает.")
        else:
            s.starttls(context=ssl.create_default_context())
        s.ehlo()
        result=s.send_message(msg,from_addr=SENDER,to_addrs=[RECIPIENT])
        if result: raise RuntimeError("SMTP не принял получателя.")

def export_protocol(command):
    if not is_export_command(command): raise ValueError("Команда не входит в список разрешённых.")
    mid,raw=fetch_current_protocol()
    msg=build_message(mid,raw)
    send_message(msg)
    return "Протокол отправлен на вашу университетскую почту."
