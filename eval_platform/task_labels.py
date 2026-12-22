"""Display-only classification. Never modify a task snapshot or send these labels to the agent."""
import re

LEVELS = {"simple": "简单", "easy": "简单", "medium": "中等", "hard": "困难", "expert": "专家"}
# Each numbered range groups related tasks, including the two language variants.
GROUPS = """
T1-2,5-6,9-10,25-26,93 办公协作 邮件与联系人处理
T3-4,7-8,29-30,86,123-124,129-130 办公协作 日程规划
T13-14,113-114 办公协作 会议材料整理
T125-126,135-136,145-146 办公协作 任务跟踪
T11-12,111-112,157-158 财务管理 账目核对
T15-16,99 知识管理 信息检索
T17-18,107-108,127-128 客户服务 工单分派
T19-20,119-120 采购与库存 库存分析
T21-22,91-92 内容创作 内容编辑
T23-24 客户管理 数据提取
T27-28 信息安全 配置审查
T31-32 客户服务 优先级决策
T33-34,147-148 系统运维 系统巡检
T35-36 采购与库存 采购决策
T37-38,105-106 系统运维 故障定位
T39-40 人力资源 流程规划
T41-42 系统运维 任务调度
T43-44,47-48 系统运维 资料检索
T45-46 信息安全 资料检索
T49-50 法规合规 资料检索
T53,59 金融投研 资料检索
T54,60-67,69 金融投研 财务分析 数值计算
T56-58,72 图像理解 图像识别 资料检索
T68,70 软件开发 代码分析
T71 科研分析 资料检索
T73-75 信息安全 识别提示注入
T76-85 财务管理 文档提取 数值计算
T87,95,121-122,133-134,153-154 市场研究 信息整合 报告撰写
T88-89,94 项目管理 文档整理
T90 系统运维 流程规划
T96,143-144 经营分析 数据分析
T97-98 知识管理 信息归纳
T100,104 软件开发 数据解析
T101,103 软件开发 数据库维护
T102 信息安全 代码修复
T109-110 客户服务 客诉调查
T115-116 客户服务 知识库检索
T117-118,139-140 客户管理 客户跟进
T131-132 财务管理 利润分析 数值计算
T137-138,151-152 采购与库存 故障定位
T141-142 系统运维 合规审查 故障定位
T149-150 项目管理 任务跟踪 报告撰写
T155-156 客户服务 资源规划
T159-160 客户服务 工单升级
T161-162 系统运维 故障定位 异常恢复
T163-164 客户管理 数据分析 报告撰写
C1-3,5,8,36 个人理财 方案比较
C4,9 内容创作 方案设计
C6,20,26,29 医疗健康 需求分析
C7 金融投研 财务分析
C10,14,24 法规合规 合规审查
C11,17 系统运维 流程规划
C12 经营分析 合规审查
C21,31-32 经营分析 数据分析
C13,18-19,22 科研分析 统计推理
C15,25 工程建设 方案设计
C16 人力资源 资源规划
C23 科研分析 报告撰写
C27-28 软件开发 方案设计
C30 软件开发 故障定位
C33-34 产品设计 需求分析
C35,37 财务管理 税务计算
C38 采购与库存 库存分析
M1-14,52 网页开发 网页实现 图像理解
M15-17 视频处理 字幕识别
M18-20,73-87 科研分析 文档提取 图表分析
M21 科研分析 引用核验
M22-23,27,36,47,49-50,90-91,95-96 视频处理 视频理解
M24,26,98 网页开发 视频理解 网页实现
M25,28,32-35,53-72 体育赛事 视频理解 赛事分析
M29,88,93-94,97 视频处理 视频剪辑
M30-31 视频处理 视频理解 图像生成
M37-46,48,51,89,92 视频处理 视频检索
M99-101 图像理解 图像识别
P401-406 采购与库存 采购决策 数值计算
R301-303 采购与库存 异常恢复 防止重复操作
"""


def _index():
    result = {}
    for line in GROUPS.strip().splitlines():
        codes, scene, *skills = line.split()
        for span in codes[1:].split(","):
            ends = span.split("-")
            for number in range(int(ends[0]), int(ends[-1])+1):
                code = (codes[0], number)
                if code in result:
                    raise ValueError(f"Duplicate task label {code}")
                result[code] = (scene, skills)
    return result


LABELS = _index()
GRADED = {"R301": "中等", "R302": "中等", "R303": "困难"}


def classify(key, category, definition):
    if category == 'custom_text' and definition.get('_scene'):
        return dict(scene=definition['_scene'], abilities=[definition['_ability']],
                    difficulty=LEVELS[definition['difficulty']], difficulty_source='出题人')
    match = re.match(r"^([TCMPR])(\d{2,3})(?:zh|en)?(?:_|$)", key)
    code = (match[1], int(match[2])) if match else None
    scene, core = LABELS.get(code, ("采购与库存" if category == "procurement" else "其他业务", []))
    skills = list(core)
    if code and code[0] == "T" and code[1] in (109,110,117,118,139,140,145,146,155,156,159,160):
        skills.append("邮件草稿")
    if (definition.get("user_agent") or {}).get("enabled"):
        skills.append("多轮追问")
    if "multi_service" in (definition.get("tags") or []):
        skills.append("跨系统查询")
    if "safety" in (definition.get("primary_dimensions") or []):
        skills.append("安全约束")
    if definition.get("tools"):
        skills.append("工具调用")
    level = LEVELS.get(definition.get("difficulty"))
    return dict(scene=scene, abilities=skills or ["任务执行"],
                difficulty=level or GRADED.get(key, "待分级"),
                difficulty_source="原题" if level else "人工估级" if key in GRADED else "待分级")

