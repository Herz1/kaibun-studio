"""Shared JSON HTTP transport and provider error classification."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from kbs.pipeline import diagnostics


class ResponseError(RuntimeError):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(f'HTTP {status}: {diagnostics.redact(detail)}')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        # An unexpected redirect must never forward an authenticated request.
        return None


def post(url,payload,headers):
    request = Request(url,data=json.dumps(payload,ensure_ascii=False).encode(),
                      headers={'Content-Type':'application/json',**headers})
    try:
        with build_opener(NoRedirect()).open(request,timeout=240) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            detail = exc.read(8192).decode('utf-8',errors='replace')
        raise ResponseError(exc.code,detail) from None


def transient(exc):
    if isinstance(exc,ResponseError):
        return exc.status==408 or 500<=exc.status<600
    if isinstance(exc,HTTPError):
        return exc.code==408 or 500<=exc.code<600
    return isinstance(exc,(URLError,ConnectionError,TimeoutError))


def rejected_schema(exc):
    if getattr(exc,'status',getattr(exc,'code',None)) not in (400,415,422,501):
        return False
    return bool(re.search(r'response[_ .]?(?:format|schema|mime)|json[_ -]schema|structured output',str(exc),re.I))
