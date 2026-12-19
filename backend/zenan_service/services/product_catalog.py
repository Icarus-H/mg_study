"""M1-04 产品线与细分专业目录（静态资料，版本随代码管理；推荐结果动态计算）。

资料来源：docs/公司业务/新加坡国际本硕升学计划.docx、中德精英人才共建计划.docx、
docs/用户研判规则/中德精英人才共建计划 —— 全专业方向名录.txt。
"""
from __future__ import annotations

from typing import Any

CATALOG_VERSION = "1.0.0"

SINGAPORE = "新加坡国际本硕升学计划"
GERMANY = "中德精英人才共建计划"

_GERMANY_MAJORS: dict[str, dict[str, Any]] = {
    "机电一体化技术": {
        "name": "机电一体化技术（Mechatronik）",
        "summary": "机械结构安装、电气控制系统调试、自动化生产线运维",
        "skills": ["机械装配", "电气控制", "PLC/机器人基础", "设备维护"],
        "employers": ["博世", "西门子", "费斯托"],
    },
    "工业机械师": {
        "name": "工业机械师（Industriemechaniker）",
        "summary": "金属加工、设备组装、机械维护与故障诊断",
        "skills": ["金属加工", "设备组装", "机械维护", "故障诊断"],
        "employers": ["大众", "戴姆勒", "采埃孚"],
    },
    "精密加工与数控技术": {
        "name": "精密加工与数控技术（Zerspanungsmechaniker）",
        "summary": "CNC 数控加工、精密模具制造、质量检测",
        "skills": ["CNC 编程", "精密加工", "模具", "质检"],
        "employers": ["蔡司", "通快", "舍弗勒"],
    },
    "自动化技术": {
        "name": "自动化技术（Automatisierungstechniker）",
        "summary": "PLC 控制、工业机器人、智能产线调试",
        "skills": ["PLC", "工业机器人", "智能产线", "系统联调"],
        "employers": ["KUKA", "ABB", "菲尼克斯"],
    },
    "汽车机电一体化": {
        "name": "汽车机电一体化（Kfz-Mechatronik）",
        "summary": "发动机电控、底盘制动、车载网络与整车维修",
        "skills": ["发动机电控", "底盘制动", "车载网络", "故障诊断"],
        "employers": ["奔驰/宝马/奥迪专营店"],
    },
    "电动汽车与高压系统": {
        "name": "电动汽车与高压系统（Elektromobilität）",
        "summary": "高压电池检修、电驱动系统维护、充电设施",
        "skills": ["高压安全", "动力电池", "电驱检修", "充电设施"],
        "employers": ["德国新能源产业链"],
    },
    "车身与车辆制造技术": {
        "name": "车身与车辆制造技术（Karosserie- und Fahrzeugbaumechaniker）",
        "summary": "车身修复、铝/碳纤维焊接、涂装",
        "skills": ["车身修复", "焊接", "涂装", "材料工艺"],
        "employers": ["OEM 车身车间"],
    },
    "建筑工程与项目管理": {
        "name": "建筑工程与项目管理（Bauprojektmanagement）",
        "summary": "施工图识读、现场协调、质量与安全管理",
        "skills": ["施工图", "现场管理", "质量安全", "项目协调"],
        "employers": ["霍赫蒂夫", "DB"],
    },
    "建筑设备与能源技术": {
        "name": "建筑设备与能源技术（Gebäudeenergie- und -technik）",
        "summary": "暖通空调、楼宇自控、节能改造",
        "skills": ["HVAC", "楼宇自控", "节能改造", "设备运维"],
        "employers": ["西门子楼宇", "威能"],
    },
    "金属构造与焊接技术": {
        "name": "金属构造与焊接技术（Metall- und Schweißtechnik）",
        "summary": "钢结构制作、管道焊接、焊缝强度检测",
        "skills": ["钢结构", "管道焊接", "无损检测", "工艺规范"],
        "employers": ["桥梁钢构企业"],
    },
    "应用软件开发": {
        "name": "应用软件开发（Anwendungsentwicklung）",
        "summary": "Java/Python 后端、数据库、ERP 系统开发",
        "skills": ["Java/Python", "数据库", "接口开发", "ERP"],
        "employers": ["SAP", "Software AG"],
    },
    "IT系统集成与网络安全": {
        "name": "IT 系统集成与网络安全（IT-Systemintegration）",
        "summary": "服务器与网络架构、系统集成、数据安全",
        "skills": ["网络架构", "服务器", "系统集成", "数据安全"],
        "employers": ["德国电信", "银行/保险"],
    },
    "综合护理与健康管理": {
        "name": "综合护理与健康管理（Gesundheits- und Krankenpflege）",
        "summary": "重症护理、急救、健康宣教",
        "skills": ["基础护理", "重症护理", "急救", "健康宣教"],
        "employers": ["公立/教会医院", "养老中心"],
    },
    "老年康养与康复治疗": {
        "name": "老年康养与康复治疗（Altenpflege & Rehabilitation）",
        "summary": "老年病护理、物理康复、认知症照护",
        "skills": ["老年护理", "物理康复", "认知症照护", "沟通关怀"],
        "employers": ["高端疗养院"],
    },
    "酒店与餐饮管理": {
        "name": "酒店与餐饮管理（Hotellerie und Gastronomie）",
        "summary": "前厅接待、宴会与餐饮运营、收益管理",
        "skills": ["前厅服务", "宴会餐饮", "收益管理", "客户沟通"],
        "employers": ["凯宾斯基", "希尔顿", "万豪"],
    },
    "航空地勤与物流管理": {
        "name": "航空地勤与物流管理（Luftverkehrskaufmann）",
        "summary": "航班调度、行李分拣、航空安全法规",
        "skills": ["航班调度", "行李分拣", "航空安全", "物流协调"],
        "employers": ["汉莎", "慕尼黑/法兰克福机场"],
    },
}

PRODUCTS: dict[str, dict[str, Any]] = {
    SINGAPORE: {
        "product_line": SINGAPORE,
        "country": "新加坡",
        "short_name": "新加坡本硕",
        "overview": "新加坡定向培养联合办学项目：国内培养基地 + 新加坡院校本科/硕士通道，学制短、门槛相对低、学历回国受教育部认证。",
        "target_students": "初中毕业生、高中在读/毕业生、中职中技学生、专科/本科毕业生",
        "service_features": [
            "国内 + 新加坡分段培养",
            "入学门槛相对低，语言薄弱可先读语言",
            "本科/硕士均有机会升读世界排名 200-500 院校",
            "学历回国可认证，可留新发展",
        ],
        "service_process": "提交报名材料 → 材料核查 → 入学笔试及面试 → 条件审核 → 缴纳第一年费用 → 发放 offer",
        "notes": "学费/学制以当年学校通知为准；本项目规则只做资格与适配度判断，最终录取以院校审核为准。",
        "tracks": {
            "sg_2plus2": {
                "name": "2+2 新加坡定向培养本科班（含 2+2+1 本硕连读）",
                "duration": "国内 2 年 + 新加坡 2 年（本科共 4 年）；本硕连读 +1 年",
                "tuition": "约 30-31 万元人民币（国内 7.5 万/年 + 学籍管理费 5 万/年；新加坡第 3 年 0 学费，第 4 年约 1.65-1.95 万新币）",
                "features": ["前两年在国内培养基地学习", "第 3 年赴新公费 0 学费留学", "第 4 年可直升新加坡本科"],
                "sub_projects": {
                    "2+2新加坡定向培养本科班": {
                        "duration": "4 年（国内 2 年 + 新加坡 2 年）",
                        "summary": "初中毕业后经 2+2 通道获得新加坡合作院校本科学历",
                    },
                    "2+2+1本硕连读": {
                        "duration": "5 年（本科 4 年 + 硕士最快 1 年）",
                        "summary": "本科毕业后可直升硕士，可申请新加坡/中国香港/中国澳门/英美澳加等 TOP200 院校硕士",
                    },
                },
            },
            "sg_05plus2": {
                "name": "0.5/1+2 新加坡定向培养本科班（含 0.5/1+2+1 本硕连读）",
                "duration": "国内 0.5/1 年 + 新加坡 2 年（本科共 2.5/3 年）；本硕连读 +1 年",
                "tuition": "约 25-26 万元人民币（国内 10 万/年 + 学籍管理费 5 万/年；新加坡第 2 年 0 学费，第 3 年约 1.65-1.95 万新币）",
                "features": ["0.5/1 年预科衔接", "新加坡第 2 年公费 0 学费", "第 3 年可直升本科"],
                "sub_projects": {
                    "0.5/1+2新加坡定向培养本科班": {
                        "duration": "2.5-3 年",
                        "summary": "高二在读/高中或中职毕业生经预科 + 新加坡 2 年取得本科学历",
                    },
                    "0.5/1+2+1本硕连读": {
                        "duration": "3.5-4 年",
                        "summary": "本科毕业后可直升硕士，最快 1 年制硕士毕业",
                    },
                },
            },
            "sg_66_96": {
                "name": "6+6 / 9+6 酒店运营·航空运营大专就业班",
                "duration": "约 1 年（6/9 个月理论 + 6 个月带薪实习）",
                "tuition": "按当年项目通知；实习期薪资约 6000-8000 元/月",
                "features": ["面向职高/中专/中职/技校学生", "年龄满 17 岁可申请", "实习结束推荐就业，就业薪资可达 15000 元/月以上"],
                "sub_projects": {
                    "6+6酒店运营大专就业班": {
                        "duration": "12 个月（6 个月理论 + 6 个月带薪实习）",
                        "summary": "酒店运营方向大专文凭就业班",
                    },
                    "9+6航空运营大专就业班": {
                        "duration": "15 个月（9 个月理论 + 6 个月带薪实习）",
                        "summary": "航空运营方向大专文凭就业班",
                    },
                },
            },
            "sg_topup": {
                "name": "一年制专升本",
                "duration": "1-1.5 年",
                "tuition": "按当年项目通知",
                "features": ["专科毕业升本科", "学制短", "学历回国可认证"],
                "sub_projects": {
                    "一年制专升本": {
                        "duration": "1-1.5 年",
                        "summary": "国内专科毕业生升读新加坡合作院校本科",
                    }
                },
            },
            "sg_master": {
                "name": "一年制本升硕",
                "duration": "最快 1 年",
                "tuition": "按当年项目通知",
                "features": ["本科毕业升硕士", "可申请多国 TOP200 院校", "学历回国可认证"],
                "sub_projects": {
                    "一年制本升硕": {
                        "duration": "最快 1 年",
                        "summary": "本科毕业生升读新加坡及多国合作院校硕士",
                    }
                },
            },
        },
    },
    GERMANY: {
        "product_line": GERMANY,
        "country": "德国",
        "short_name": "中德精英",
        "overview": "德国双元制职业教育：企业实践 + 职业学校理论交替培养，培训期间企业发放补贴、免学费，结业取得 IHK/HWK 职业资格证书。",
        "target_students": "18-35 岁、高中及以上学历、动手与逻辑能力较强、无犯罪记录",
        "service_features": [
            "省属教育国企签约，全程服务",
            "银行全额低息贷款支持",
            "免学费、培训期间享津贴（以机电一体化为例：第 1 年 880 欧/月、第 2 年 950 欧/月、第 3 年 1030 欧/月）",
            "结业后可与实习企业签订劳动合同，平均薪资约 2100-3500 欧/月",
            "可升学（申请德国大学免德福、免 APS 审核）",
            "在德连续工作满 5 年可申请德国永居",
        ],
        "service_process": "填写申请表 → 材料预审 → 签服务协议 → 国内德语 B1 培训 → 匹配德国企业面试 → 获职业培训合同 → 办理签证 → 赴德入职",
        "notes": "德语 B1 通常需线下封闭式实训 6-12 个月；企业匹配以收到职业培训合同为准；费用与补贴以企业合同为准。",
        "tracks": {
            "de_dual_training": {
                "name": "德国双元制职业培训（IHK/HWK 证书）",
                "duration": "2-3.5 年（依职业方向）",
                "tuition": "免学费；培训期间企业发放津贴",
                "features": ["企业与职校双元培养", "每周 3-4 天企业实践 + 8-12 课时职校理论", "IHK/HWK 证书欧盟认可"],
                "sub_projects": {
                    "机电一体化技术": _GERMANY_MAJORS["机电一体化技术"],
                    "工业机械师": _GERMANY_MAJORS["工业机械师"],
                    "精密加工与数控技术": _GERMANY_MAJORS["精密加工与数控技术"],
                    "自动化技术": _GERMANY_MAJORS["自动化技术"],
                    "汽车机电一体化": _GERMANY_MAJORS["汽车机电一体化"],
                    "电动汽车与高压系统": _GERMANY_MAJORS["电动汽车与高压系统"],
                    "车身与车辆制造技术": _GERMANY_MAJORS["车身与车辆制造技术"],
                    "建筑工程与项目管理": _GERMANY_MAJORS["建筑工程与项目管理"],
                    "建筑设备与能源技术": _GERMANY_MAJORS["建筑设备与能源技术"],
                    "金属构造与焊接技术": _GERMANY_MAJORS["金属构造与焊接技术"],
                    "应用软件开发": _GERMANY_MAJORS["应用软件开发"],
                    "IT系统集成与网络安全": _GERMANY_MAJORS["IT系统集成与网络安全"],
                    "综合护理与健康管理": _GERMANY_MAJORS["综合护理与健康管理"],
                    "老年康养与康复治疗": _GERMANY_MAJORS["老年康养与康复治疗"],
                    "酒店与餐饮管理": _GERMANY_MAJORS["酒店与餐饮管理"],
                    "航空地勤与物流管理": _GERMANY_MAJORS["航空地勤与物流管理"],
                },
            }
        },
    },
}

PRODUCT_LINES: list[str] = list(PRODUCTS.keys())


def list_catalog() -> dict[str, Any]:
    """产品线目录（列表页摘要）。"""
    items = []
    for line, product in PRODUCTS.items():
        items.append(
            {
                "product_line": line,
                "country": product["country"],
                "short_name": product["short_name"],
                "overview": product["overview"],
                "target_students": product["target_students"],
                "service_features": product["service_features"],
                "track_count": len(product["tracks"]),
                "major_count": sum(len(track["sub_projects"]) for track in product["tracks"].values()),
                "tracks": [
                    {"track_id": tid, "name": track["name"], "duration": track["duration"]}
                    for tid, track in product["tracks"].items()
                ],
            }
        )
    return {"catalog_version": CATALOG_VERSION, "total": len(items), "items": items}


def get_product(product_line: str | None) -> dict[str, Any] | None:
    if not product_line:
        return None
    product = PRODUCTS.get(product_line)
    if product is None:
        return None
    view = dict(product)
    view["catalog_version"] = CATALOG_VERSION
    return view


def track_detail(product_line: str, track_id: str) -> dict[str, Any] | None:
    product = PRODUCTS.get(product_line)
    if not product:
        return None
    track = product["tracks"].get(track_id)
    if not track:
        return None
    return {"track_id": track_id, **track}


def sub_project_detail(product_line: str, track_id: str, sub_name: str) -> dict[str, Any] | None:
    track = (PRODUCTS.get(product_line) or {}).get("tracks", {}).get(track_id) or {}
    item = (track.get("sub_projects") or {}).get(sub_name)
    if item is None:
        return None
    return {"name": sub_name, **item}
