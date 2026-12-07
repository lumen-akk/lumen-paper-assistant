#!/usr/bin/env python3
"""Read-only final PPT text/font contracts, baseline data guards and render-review binding.

No rendering, formula execution or automatic semantic/legibility judgement.
Legacy plans without visible_texts remain readable, with an explicit coverage warning.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from zipfile import ZipFile
import xml.etree.ElementTree as ET
from pptx_inventory import inventory

NS={'a':'http://schemas.openxmlformats.org/drawingml/2006/main',
    'p':'http://schemas.openxmlformats.org/presentationml/2006/main'}
ROLES={'chapter','topic','body','caption'}
COVER_ROLES={'english':'chapter','chinese':'topic','publication':'body'}
compact=lambda s: re.sub(r'\s+','',s)
def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def positive(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>0
def issue(code,message,**kw): return {'code':code,'message':message,**kw}

def validate_cover_design(design):
    """Optional cover typography; omission preserves legacy role-based defaults."""
    if 'cover_text_roles' not in design: return []
    supplied=design['cover_text_roles']; errors=[]
    if not isinstance(supplied,dict) or set(supplied)!=set(COVER_ROLES):
        return [issue('cover_design_roles','cover_text_roles 需要 english、chinese、publication 三组参数。')]
    for key,value in supplied.items():
        if not isinstance(value,dict) or set(value)-{'size','leading','font_family'}:
            errors.append(issue('cover_design_role','封面参数只接受 size、leading 和可选 font_family。',cover_role=key)); continue
        if not positive(value.get('size')) or not positive(value.get('leading')):
            errors.append(issue('cover_design_number','封面字号和行高需要有限正数。',cover_role=key))
        if 'font_family' in value and (not isinstance(value['font_family'],str) or not value['font_family'].strip()):
            errors.append(issue('cover_design_font','封面字体需要非空文本。',cover_role=key))
    english=supplied.get('english'); chinese=supplied.get('chinese')
    if isinstance(english,dict) and isinstance(chinese,dict) and positive(english.get('size')) and positive(chinese.get('size')) and english['size']<=chinese['size']:
        errors.append(issue('cover_design_hierarchy','封面英文原题字号必须严格大于中文译名字号。'))
    return errors

def contract_typography(item,design):
    """Resolve the same cover defaults as cover(); explicit contract overrides win."""
    cover_role=item.get('cover_role')
    setting={}
    if cover_role in COVER_ROLES:
        supplied=design.get('cover_text_roles',{})
        if isinstance(supplied,dict) and isinstance(supplied.get(cover_role),dict): setting=supplied[cover_role]
    ordinary=design.get('text_roles',{}).get(item.get('role'),{})
    size=item.get('size_css_px',setting.get('size',ordinary.get('size')))
    family=item.get('font_family',setting.get('font_family',
        'Times New Roman' if cover_role=='english' else design.get('font_family')))
    return size,family

def validate_contract(slide,design):
    errors=validate_cover_design(design)
    values=slide.get('visible_texts')
    if values is None: return errors
    if not isinstance(values,list) or not values:
        return [issue('visible_contract_type','visible_texts 必须为非空对象列表。')]
    names=set()
    for item in values:
        if not isinstance(item,dict):
            errors.append(issue('visible_contract_item','每项必须为对象。')); continue
        for k in ('name','text','role'):
            if not isinstance(item.get(k),str) or not item[k].strip():
                errors.append(issue('visible_contract_field',f'{k} 需要非空文本。'))
        name=item.get('name')
        if isinstance(name,str):
            if name in names: errors.append(issue('visible_contract_duplicate','对象名称重复。',name=name))
            names.add(name)
        if not isinstance(item.get('role'),str) or item['role'] not in ROLES: errors.append(issue('visible_contract_role','无效文字角色。'))
        if 'size_css_px' in item and not positive(item['size_css_px']):
            errors.append(issue('visible_contract_size','字号需要有限正数。'))
        if 'font_family' in item and (not isinstance(item['font_family'],str) or not item['font_family'].strip()):
            errors.append(issue('visible_contract_font','字体需要非空文本。'))
        if 'cover_role' in item:
            if slide.get('role')!='cover' or not isinstance(item['cover_role'],str) or item['cover_role'] not in COVER_ROLES:
                errors.append(issue('cover_contract_role','cover_role 仅用于封面，取值 english/chinese/publication。'))
            elif item.get('role')!=COVER_ROLES[item['cover_role']]:
                errors.append(issue('cover_contract_role_mapping','封面保留英文 chapter、中文 topic、期刊 body 的原文字角色；cover_role 单独声明含义。'))
    topics=[i for i in values if isinstance(i,dict) and i.get('role')=='topic']
    is_cover=slide.get('role')=='cover'
    explicit_cover=is_cover and ('cover_text_roles' in design or any(isinstance(i,dict) and 'cover_role' in i for i in values))
    if explicit_cover:
        groups={key:[i for i in values if isinstance(i,dict) and i.get('cover_role')==key] for key in COVER_ROLES}
        if any(len(items)!=1 for items in groups.values()):
            errors.append(issue('cover_contract_complete','新版封面必须唯一记录英文原题、中文译名与期刊年份的 cover_role。'))
        else:
            if groups['english'][0].get('text')!=slide.get('title'):
                errors.append(issue('cover_contract_title','封面计划 title 必须等于英文原题，不用中文译名冒充原题。'))
            english_size,_=contract_typography(groups['english'][0],design)
            chinese_size,_=contract_typography(groups['chinese'][0],design)
            if positive(english_size) and positive(chinese_size) and english_size<=chinese_size:
                errors.append(issue('cover_contract_hierarchy','封面实际契约中的英文原题字号必须严格大于中文译名字号。'))
        if len(topics)!=1:
            errors.append(issue('cover_contract_topic','封面需要唯一的中文 topic 文字角色。'))
    elif len(topics)!=1 or topics[0].get('text')!=slide.get('title'):
        errors.append(issue('visible_contract_title','契约中唯一 topic 必须等于本页计划标题。'))
    if slide.get('navigation_text') is not None:
        chapters=[i for i in values if isinstance(i,dict) and i.get('role')=='chapter']
        if len(chapters)!=1 or chapters[0].get('text')!=slide['navigation_text']:
            errors.append(issue('visible_contract_navigation','章节导航必须读取同一计划映射。'))
    chapter=[i for i in values if isinstance(i,dict) and i.get('role')=='chapter']
    if not is_cover and len(topics)==1 and len(chapter)==1:
        hierarchy=design.get('title_hierarchy',{})
        primary=hierarchy.get('primary','chapter') if isinstance(hierarchy,dict) else 'chapter'
        pairs={'topic':topics[0],'chapter':chapter[0]}
        secondary='chapter' if primary=='topic' else 'topic'
        sizes={k:v.get('size_css_px',design.get('text_roles',{}).get(k,{}).get('size')) for k,v in pairs.items()}
        if positive(sizes.get(primary)) and positive(sizes.get(secondary)) and sizes[primary]<=sizes[secondary]:
            errors.append(issue('visible_contract_hierarchy','实际文字契约的主标题字号必须大于导航字号。'))
    return errors

def _fonts(root,shape_id):
    """Resolve explicit run/paragraph/shape defaults only; inherited/theme fonts fail closed."""
    out=[]
    for sp in root.findall('.//p:sp',NS):
        nv=sp.find('p:nvSpPr/p:cNvPr',NS)
        if nv is None or nv.get('id')!=shape_id: continue
        tx=sp.find('p:txBody',NS)
        if tx is None: continue
        default=tx.find('a:lstStyle/a:lvl1pPr/a:defRPr',NS)
        body=tx.find('a:bodyPr',NS)
        autofit=bool(body is not None and (body.find('a:normAutofit',NS) is not None or body.find('a:spAutoFit',NS) is not None))
        for p in tx.findall('a:p',NS):
            para=p.find('a:pPr/a:defRPr',NS)
            for r in list(p):
                if r.tag not in ('{'+NS['a']+'}r','{'+NS['a']+'}fld'): continue
                t=r.find('a:t',NS)
                if t is None or not (t.text or '').strip(): continue
                props=[x for x in [r.find('a:rPr',NS),para,default] if x is not None]
                size=next((x.get('sz') for x in props if x.get('sz') is not None),None)
                families={}
                for key in ('latin','ea','cs'):
                    value=next((x.find('a:'+key,NS).get('typeface') for x in props
                                if x.find('a:'+key,NS) is not None),None)
                    if value: families[key]=value
                out.append({'text':t.text,'size_hundredth_pt':int(size) if size and size.isdigit() else None,
                            'families':families,'autofit':autofit})
    return out

def _occlusion_screen(root):
    """Direct unrotated shapes only: possible foreground coverage, never a visibility verdict."""
    texts=[]; covers=[]; warnings=[]
    tree=root.find('p:cSld/p:spTree',NS)
    if tree is None: return warnings
    for order,node in enumerate(tree):
        if node.tag=='{'+NS['p']+'}grpSp':
            warnings.append(issue('occlusion_group_geometry_unresolved','组变换遮挡未自动解析，需要实际查看。')); continue
        x=node.find('p:spPr/a:xfrm',NS)
        if x is None: continue
        off=x.find('a:off',NS);ext=x.find('a:ext',NS)
        if off is None or ext is None: continue
        try: box=[float(off.get(k)) for k in ('x','y')]+[float(ext.get(k)) for k in ('cx','cy')]
        except (ValueError,TypeError): continue
        nv=node.find('.//p:cNvPr',NS);name=nv.get('name','') if nv is not None else ''
        if x.get('rot','0')!='0':
            warnings.append(issue('occlusion_rotation_unresolved','旋转对象遮挡需实际查看。',name=name)); continue
        if node.find('p:txBody',NS) is not None and node.findall('.//a:t',NS): texts.append((order,name,box))
        if node.tag=='{'+NS['p']+'}pic' or node.find('p:spPr/a:solidFill',NS) is not None: covers.append((order,name,box))
    for ti,tn,t in texts:
        for ci,cn,c in covers:
            if ci<=ti: continue
            width=min(t[0]+t[2],c[0]+c[2])-max(t[0],c[0])
            height=min(t[1]+t[3],c[1]+c[3])-max(t[1],c[1])
            if width>0 and height>0:
                warnings.append(issue('potential_text_occlusion','后绘制图片／填充对象与文字框相交；需实际核对遮挡。',text_name=tn,foreground_name=cn))
    return warnings

def check_visible_contract(plan,pptx,selected=None):
    actual=inventory(pptx)
    errors=[]; warnings=[]; checks=[]
    for x in actual['issues']:
        (errors if x.get('severity')=='error' else warnings).append(issue('delivery_inventory_issue',x['message'],detail=x))
    slides=plan.get('slides',[])
    if len(slides)!=actual['slide_count']:
        errors.append(issue('delivery_page_count','最终页数与计划不一致。'))
        return {'ok':False,'errors':errors,'warnings':warnings,'checks':checks,'complete':False}
    complete=selected is None
    chosen=set(selected) if selected is not None else {s['id'] for s in slides}
    design=plan.get('design',{})
    with ZipFile(pptx) as z:
        for s,page in zip(slides,actual['slides']):
            if s['id'] not in chosen: continue
            warnings.extend({**w,'slide_id':s['id']} for w in _occlusion_screen(ET.fromstring(z.read(page['part']))))
            contract=s.get('visible_texts')
            if contract is None:
                complete=False
                warnings.append(issue('visible_contract_absent','旧计划未声明全文契约；未核对全部正文或导出字号。',slide_id=s['id'])); continue
            problems=validate_contract(s,design)
            errors.extend({**e,'slide_id':s['id']} for e in problems)
            if problems: continue
            if page['hidden']: errors.append(issue('delivery_hidden_slide','契约页面被隐藏。',slide_id=s['id']))
            texts={}
            for t in page['texts']: texts.setdefault(t['name'],[]).append(t)
            expected={i['name'] for i in contract}
            for name in set(texts)-expected:
                errors.append(issue('visible_unmapped_text','最终存在未纳入契约的原生文字。',slide_id=s['id'],name=name))
            for item in contract:
                records=texts.get(item['name'],[])
                if len(records)!=1:
                    errors.append(issue('visible_object_missing_or_ambiguous','文字对象缺失或名称不唯一。',slide_id=s['id'],name=item['name'])); continue
                record=records[0]
                if compact(record['text'])!=compact(item['text']):
                    errors.append(issue('visible_text_mismatch','最终文字与生成前契约不一致。',slide_id=s['id'],name=item['name']))
                if record.get('kind')!='text':
                    warnings.append(issue('visible_font_not_resolved','表格或其他文字对象字体未解析，需要单独检查。',name=item['name']))
                    complete=False; continue
                root=ET.fromstring(z.read(record['owner_part']))
                runs=_fonts(root,record['shape_id'])
                size,family=contract_typography(item,design)
                if not positive(size) or not family:
                    errors.append(issue('visible_font_expectation','契约缺少可解析的字号或字体。',name=item['name'])); continue
                expected_size=round(size*75)
                if not runs:
                    errors.append(issue('visible_font_unresolved','未解析到实际文字运行属性。',name=item['name']))
                for run in runs:
                    if run['size_hundredth_pt']!=expected_size:
                        errors.append(issue('visible_font_size_mismatch','导出运行字号不符合契约；CSS px × 75 = 百分之一磅。',name=item['name'],expected=expected_size,actual=run['size_hundredth_pt']))
                    # Require latin; inspect ea/cs too when exporter supplies them.
                    if not run['families'].get('latin') or any(f!=family for f in run['families'].values()):
                        errors.append(issue('visible_font_family_mismatch','实际字体缺失、主题未解析或与契约不同。',name=item['name'],actual=run['families']))
                    if run['autofit']: errors.append(issue('visible_autofit','自动缩放使声明字号不足以证明实际显示字号。',name=item['name']))
                checks.append({'slide_id':s['id'],'name':item['name'],'runs':len(runs),'expected_size_hundredth_pt':expected_size})
    if digest(pptx)!=actual['pptx_sha256']: errors.append(issue('delivery_input_changed','检查过程中 PPT 发生变化。'))
    return {'ok':not errors,'errors':errors,'warnings':warnings,'checks':checks,'complete':complete and not errors,
            'pptx_sha256':actual['pptx_sha256']}

def compare_data(baseline,pptx):
    before,after=inventory(baseline),inventory(pptx)
    errors=[]; warnings=[]; checks=[]
    for inv in (before,after):
        for x in inv['issues']:
            (errors if x.get('severity')=='error' else warnings).append(issue('data_inventory_issue',x['message'],detail=x))
    if before['slide_count']!=after['slide_count']:
        errors.append(issue('data_page_mapping','页数变化，无法自动按原页序核验数据对象。'))
    for bp,ap in zip(before['slides'],after['slides']):
        for kind in ('charts','tables'):
            old,new=bp[kind],ap[kind]
            if len(old)!=len(new): errors.append(issue('data_object_count',f'{kind} 对象数量变化。',page=bp['page']))
            for b,a in zip(old,new):
                # Page/order/shape ID mapping is conservative. A deliberate
                # reorder needs an independently reviewed source mapping.
                if b['shape_id']!=a['shape_id'] or b['scope']!=a['scope']:
                    warnings.append(issue('data_object_mapping_review','对象身份变化；继续按页序检查数据差异，源映射须人工确认。',page=bp['page'],kind=kind))
                if kind=='charts':
                    if b.get('data_signature')!=a.get('data_signature'):
                        errors.append(issue('chart_cache_changed','图表缓存／公式变化或丢失。',page=bp['page']))
                    bw,aw=b.get('workbooks',[]),a.get('workbooks',[])
                    if len(bw)!=len(aw): errors.append(issue('chart_workbook_loss','输入引用的工作簿数量变化或丢失。',page=bp['page'],before=len(bw),after=len(aw)))
                    elif bw and [w.get('sha256') for w in bw]!=[w.get('sha256') for w in aw]:
                        # Check actual key accepted by inventory; never certify
                        # changed workbook bytes from cache equality alone.
                        warnings.append(issue('chart_workbook_changed','工作簿字节发生变化，需核对可编辑数据。',page=bp['page']))
                    if b.get('workbook_signature')!=a.get('workbook_signature') and bw and aw:
                        warnings.append(issue('chart_workbook_binding_changed','工作簿内容或关系绑定变化，需核对。',page=bp['page']))
                    checks.append({'page':bp['page'],'kind':kind,'cache_only_allowed':not bw and not aw,'input_workbooks':len(bw),'output_workbooks':len(aw)})
                elif b['content_signature']!=a['content_signature']:
                    errors.append(issue('table_content_changed','原生表格内容变化。',page=bp['page']))
    if digest(baseline)!=before['pptx_sha256'] or digest(pptx)!=after['pptx_sha256']:
        errors.append(issue('data_input_changed','数据核验过程中输入发生变化。'))
    return {'ok':not errors,'errors':errors,'warnings':warnings,'checks':checks,
            'baseline_sha256':before['pptx_sha256'],'pptx_sha256':after['pptx_sha256']}

def review_binding(review,pptx,plan):
    errors=[]
    if not isinstance(review,dict): return {'ok':False,'errors':[issue('review_type','实际查看记录必须为对象。')]}
    if review.get('pptx_sha256')!=digest(pptx): errors.append(issue('review_file_identity','实际查看记录未绑定最终 PPT 哈希。'))
    pages=review.get('pages',[])
    if not isinstance(pages,list) or any(not isinstance(p,dict) for p in pages) or [p.get('page') for p in pages]!=list(range(1,len(plan['slides'])+1)):
        errors.append(issue('review_page_coverage','实际逐页查看记录不完整。')); pages=[]
    for p in pages:
        for flag in ('text_readable','conditions_readable','images_readable','no_unintended_occlusion','semantics_checked'):
            if p.get(flag) is not True: errors.append(issue('review_unresolved',f'页面实际查看尚未确认 {flag}。',page=p['page']))
        png=Path(p.get('png_path',''))
        if not png.is_file() or p.get('png_sha256')!=digest(png): errors.append(issue('review_png_identity','预览文件缺失或哈希不符。',page=p['page']))
        viewport=p.get('viewport_pixels')
        if not isinstance(viewport,list) or len(viewport)!=2 or not all(positive(v) for v in viewport):
            errors.append(issue('review_display_size','缺少实际查看尺寸。',page=p['page']))
    return {'ok':not errors,'errors':errors,'basis':'人工实际查看声明与文件绑定；程序不自动判断可读性、遮挡或语义。'}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    compare=sub.add_parser('compare',help='Compare native chart/table data against an input PPT')
    compare.add_argument('--baseline',type=Path,required=True)
    check=sub.add_parser('check',help='Check final text/fonts, optional input baseline and actual render review')
    check.add_argument('--plan',type=Path,required=True)
    check.add_argument('--baseline',type=Path)
    check.add_argument('--review',type=Path)
    for p in (compare,check):
        p.add_argument('--pptx',type=Path,required=True); p.add_argument('--out',type=Path)
    args=parser.parse_args(argv)
    try:
        from report_plan import load_json,check_plan
        inputs=[args.pptx]
        if args.baseline: inputs.append(args.baseline)
        if args.command=='compare': report=compare_data(args.baseline,args.pptx)
        else:
            inputs.append(args.plan); plan=load_json(args.plan)
            base=check_plan(plan); report=check_visible_contract(plan,args.pptx) if base['ok'] else {'ok':False,'errors':base['errors'],'warnings':[],'complete':False}
            report['plan_sha256']=digest(args.plan)
            if args.baseline:
                data=compare_data(args.baseline,args.pptx); report['data_check']=data
                report['errors']+=data['errors']; report['warnings']+=data['warnings']
            if args.review:
                inputs.append(args.review); reviewed=review_binding(load_json(args.review),args.pptx,plan)
                report['render_review']=reviewed; report['errors']+=reviewed['errors']
            else: report['warnings'].append(issue('actual_render_review_required','尚未提供逐页实际尺寸、遮挡与语义查看记录。'))
        report['document_kind']='report_delivery_check'
        report['ok']=not report['errors']
        report['status']='failed' if not report['ok'] else ('review_required' if report['warnings'] or (args.command=='check' and not report.get('complete')) else 'passed')
        rendered=json.dumps(report,ensure_ascii=False,indent=2)+'\n'
        if args.out:
            target=args.out.resolve()
            if target.exists() or target.suffix.lower() in {'.pptx','.pptm'} or target.name.lower() in {'state.json','reader-insights.json','report-plan.json'} or any(target==p.resolve() for p in inputs):
                raise ValueError('输出不能覆盖现有文件、输入或阅读状态。')
            target.parent.mkdir(parents=True,exist_ok=True); target.write_text(rendered,encoding='utf-8')
        print(rendered,end='')
        return 0 if report['status']=='passed' else 1
    except (OSError,ValueError,TypeError,KeyError,ET.ParseError) as exc:
        print(json.dumps({'ok':False,'errors':[issue('delivery_input_or_io',str(exc))]},ensure_ascii=False)); return 2
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
