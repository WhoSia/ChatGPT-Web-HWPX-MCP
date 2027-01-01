"""Bounded, classified public boundary check with cold-start route retries."""
import argparse
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

DOC_PATH_PREFIX = 'docs/'


def classify(status, body, version, commit=None):
    if status == 429:
        return 'EXTERNAL_RATE_LIMIT'
    if status != 200:
        return 'EXTERNAL_SERVICE_UNAVAILABLE'
    if not isinstance(body, dict) or 'version' not in body:
        return 'MALFORMED_HEALTH_RESPONSE'
    if body['version'] != version or (commit and body.get('release_commit') != commit):
        return 'PRODUCTION_VERSION_STALE'
    if (body.get('oauth', {}).get('durable_store_reachable') is not True
            or body.get('documents', {}).get('durable_store_reachable') is not True):
        return 'DURABLE_STORE_UNAVAILABLE'
    phase = re.search(r'-p(\d+)\.(\d+)$', version)
    if (phase and (int(phase[1]), int(phase[2])) >= (4, 14)
            and body.get('p414_evidence', {}).get('durable_store_reachable') is not True):
        return 'DURABLE_STORE_UNAVAILABLE'
    return 'READY'


def request(url, post=False):
    data = b'{"jsonrpc":"2.0","id":1,"method":"ping"}' if post else None
    req = urllib.request.Request(url, data=data, headers={'Content-Type':'application/json', 'Accept':'application/json, text/event-stream'})
    www_authenticate = None
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw=r.read(100_000); status=r.status; retry=r.headers.get('Retry-After')
            www_authenticate=r.headers.get('WWW-Authenticate')
    except urllib.error.HTTPError as e:
        status=e.code; raw=e.read(100_000); retry=e.headers.get('Retry-After')
        www_authenticate=e.headers.get('WWW-Authenticate')
    except (OSError, TimeoutError):
        return 0, None, None, None
    try: body=json.loads(raw)
    except (ValueError, UnicodeError): body=None
    return status, body, retry, www_authenticate


def _normalize_fetch(result):
    """Accept the legacy 3-tuple fetch and the header-aware 4-tuple fetch."""
    if len(result) == 3:
        status, body, retry = result
        return status, body, retry, None
    status, body, retry, www_authenticate = result
    return status, body, retry, www_authenticate


def _scopes(body):
    scopes = body.get('scopes_supported') if isinstance(body, dict) else None
    return scopes if isinstance(scopes, list) else []


def validate_protected_resource(base, status, body):
    """RFC 9728 contract: canonical resource, hwpx + offline_access, no trailing slash."""
    if status != 200 or not isinstance(body, dict):
        return False, 'http_status' if status != 200 else 'malformed_body'
    if body.get('resource') != base + '/mcp':
        return False, 'resource_mismatch'
    scopes = _scopes(body)
    if 'hwpx' not in scopes:
        return False, 'missing_hwpx_scope'
    if 'offline_access' not in scopes:
        return False, 'missing_offline_access_scope'
    servers = body.get('authorization_servers')
    if not isinstance(servers, list) or not servers or servers[0] != base:
        return False, 'authorization_server_mismatch_or_trailing_slash'
    return True, 'ok'


def validate_authorization_server(base, status, body):
    """RFC 8414 contract: exact issuer, PKCE S256, 'none' auth method, offline_access."""
    if status != 200 or not isinstance(body, dict):
        return False, 'http_status' if status != 200 else 'malformed_body'
    if body.get('issuer') != base:
        return False, 'issuer_mismatch_or_trailing_slash'
    for key in ('authorization_endpoint', 'token_endpoint', 'registration_endpoint'):
        if not body.get(key):
            return False, f'missing_{key}'
    scopes = _scopes(body)
    if 'hwpx' not in scopes or 'offline_access' not in scopes:
        return False, 'missing_scope'
    if 'S256' not in (body.get('code_challenge_methods_supported') or []):
        return False, 'missing_pkce_s256'
    if 'none' not in (body.get('token_endpoint_auth_methods_supported') or []):
        return False, 'missing_none_auth_method'
    return True, 'ok'


def validate_unauthorized_mcp(base, status, www_authenticate):
    """An unauthenticated /mcp POST must be 401 with a Bearer resource_metadata pointer."""
    if status != 401:
        return False, 'expected_401'
    header = str(www_authenticate or '')
    if not header.startswith('Bearer '):
        return False, 'missing_bearer_challenge'
    metadata_url = base + '/.well-known/oauth-protected-resource/mcp'
    if f'resource_metadata="{metadata_url}"' not in header:
        return False, 'missing_resource_metadata_pointer'
    return True, 'ok'


def validate_boundary_check(path, base, status, body, www_authenticate=None):
    if 'protected-resource' in path:
        return validate_protected_resource(base, status, body)
    if 'authorization-server' in path:
        return validate_authorization_server(base, status, body)
    return validate_unauthorized_mcp(base, status, www_authenticate)


def _run_git(args, repo_root):
    return subprocess.run(['git', *args], cwd=repo_root, capture_output=True, text=True)


def is_doc_only_lag(observed, expected, *, repo_root='.', run=None):
    """True when `expected` only adds/modifies Markdown under docs/ after `observed`."""
    if not observed or not expected or observed == expected:
        return False
    runner = run or _run_git
    ancestor = runner(['merge-base', '--is-ancestor', observed, expected], repo_root)
    if getattr(ancestor, 'returncode', 1) != 0:
        return False
    diff = runner(['diff', '--name-only', f'{observed}..{expected}'], repo_root)
    if getattr(diff, 'returncode', 1) != 0:
        return False
    names = [line.strip() for line in str(getattr(diff, 'stdout', '')).splitlines() if line.strip()]
    if not names:
        return False
    return all(name.lower().endswith('.md') or name.startswith(DOC_PATH_PREFIX) for name in names)


def verify(base, version, commit, fetch=request, sleep=time.sleep, doc_only_lag=None):
    observations=[]
    state=None
    docs_only_lag_info=None
    # At most 8 health calls over ~6 minutes, followed by three boundary calls.
    for attempt in range(8):
        started=time.perf_counter()
        status, body, retry, _ = _normalize_fetch(fetch(base+'/health'))
        elapsed_ms=round((time.perf_counter()-started)*1000,3)
        state=classify(status,body,version,commit)
        observation={'attempt':attempt+1,'http_status':status,'state':state,
                     'latency_ms':elapsed_ms,
                     'observed_version':body.get('version') if isinstance(body,dict) else None,
                     'observed_commit':body.get('release_commit') if isinstance(body,dict) else None}
        # Deployment is manual; a docs-only commit after the deployed release
        # must not fail the release gate (PRODUCTION_VERSION_STALE false positive).
        if (state=='PRODUCTION_VERSION_STALE' and doc_only_lag is not None
                and isinstance(body,dict) and body.get('version')==version):
            observed=body.get('release_commit')
            if observed and doc_only_lag(observed, commit):
                docs_only_lag_info={'observed_commit':observed,'expected_commit':commit,
                                    'classification':'DEPLOY_PENDING_DOCS_ONLY'}
                observation['state']='DEPLOY_PENDING_DOCS_ONLY'
                print(f"::warning::DEPLOY_PENDING_DOCS_ONLY observed={observed} expected={commit}",flush=True)
                state='READY'
        observations.append(observation)
        print(json.dumps(observation),flush=True)
        if state=='READY': break
        if attempt<7:
            delay=min(60,10*2**attempt)
            if retry and str(retry).isdigit(): delay=max(delay,min(60,int(retry)))
            sleep(delay)
    if state!='READY': return {'ok':False,'classification':state,'observations':observations}
    checks=[('/.well-known/oauth-protected-resource/mcp',False),('/.well-known/oauth-authorization-server',False),('/mcp',True)]
    boundary_checks=[]
    for path,post in checks:
        attempts=[]
        elapsed_total=0.0
        valid=False
        reason='not_evaluated'
        # Render free instances can return its own 503 wake-up interstitial
        # immediately after /health has become ready. Retry only transient
        # transport/unavailable statuses; semantic mismatches still fail closed.
        for attempt in range(4):
            started=time.perf_counter()
            status,body,_,www_authenticate=_normalize_fetch(fetch(base+path,post=post))
            elapsed_ms=round((time.perf_counter()-started)*1000,3)
            elapsed_total+=elapsed_ms
            valid,reason=validate_boundary_check(path,base,status,body,www_authenticate)
            attempt_record={'attempt':attempt+1,'http_status':status,'latency_ms':elapsed_ms,'valid':valid}
            if not valid:
                attempt_record['reason']=reason
            attempts.append(attempt_record)
            if valid or status not in (0,503) or attempt==3:
                break
            sleep((5,15,30)[attempt])
        check={'path':path,'http_status':status,'latency_ms':round(elapsed_total,3),'valid':valid,'attempts':attempts}
        if not valid:
            check['reason']=reason
        boundary_checks.append(check)
        if not valid:
            result={'ok':False,'classification':'EXTERNAL_RATE_LIMIT' if status==429 else 'PROTECTED_BOUNDARY_FAILURE',
                    'path':path,'status':status,'reason':reason,'observations':observations,'boundary_checks':boundary_checks}
            if docs_only_lag_info: result['docs_only_lag']=docs_only_lag_info
            return result
    result={'ok':True,'classification':'PRODUCTION_BOUNDARY_PASS','observations':observations,'boundary_checks':boundary_checks}
    if docs_only_lag_info: result['docs_only_lag']=docs_only_lag_info
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base-url',required=True);p.add_argument('--version',default='0.40.0-p4.15');p.add_argument('--commit');p.add_argument('--receipt',default='production-boundary.json')
    p.add_argument('--allow-doc-only-lag',action='store_true',help='Treat a deployed commit behind HEAD by only *.md/docs/ changes as a warning')
    p.add_argument('--repo-root',default='.')
    a=p.parse_args()
    doc_only_lag=None
    if a.allow_doc_only_lag:
        doc_only_lag=lambda observed, expected: is_doc_only_lag(observed, expected, repo_root=a.repo_root)
    result=verify(a.base_url.rstrip('/'),a.version,a.commit,doc_only_lag=doc_only_lag)
    Path(a.receipt).write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result));raise SystemExit(0 if result['ok'] else 1)
