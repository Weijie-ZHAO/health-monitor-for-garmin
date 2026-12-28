"""建议和评价的依据。每条是：一句话结论、原文链接。"""

from __future__ import annotations

from dataclasses import dataclass

from .i18n import tr

SOURCES = {
    "睡眠时长": (tr("成人每晚至少 7 小时：美国睡眠医学会与睡眠研究会共识，2015"), "https://pubmed.ncbi.nlm.nih.gov/25979105/"),
    "连续睡不够": (tr("连续 14 晚不超过 6 小时，认知表现相当于最多两晚没睡，本人却不太察觉：Van Dongen 等，2003"),
              "https://pubmed.ncbi.nlm.nih.gov/12683469/"),
    "咖啡因": (tr("想不影响睡眠时长，一杯咖啡（约 107 毫克咖啡因）应在睡前 8.8 小时以前喝：Gardiner 等，2023"),
            "https://pubmed.ncbi.nlm.nih.gov/36870101/"),
    "小睡": (tr("夜里睡得少时，10 分钟的午后小睡总体效果最好：Brooks 与 Lack，2006"), "https://pubmed.ncbi.nlm.nih.gov/16796222/"),
    "运动": (tr("睡眠不超过 6 小时，运动表现平均下降约 7.6%，下午和晚上更明显：Craven 等，2022"),
           "https://pubmed.ncbi.nlm.nih.gov/35708888/"),
    "开车": (tr("只睡 4 到 5 小时，车祸率约为睡够 7 小时者的 4.3 倍：AAA 交通安全基金会，2016"),
           "https://aaafoundation.org/acute-sleep-deprivation-risk-motor-vehicle-crash-involvement/"),
    "光线": (tr("睡前至少 3 小时起调暗灯光：Brown 等，2022"), "https://doi.org/10.1371/journal.pbio.3001571"),
    "作息": (tr("作息规律很重要；平时没睡够，休息日可多睡 1 到 2 小时：美国国家睡眠基金会共识，2023"),
           "https://pubmed.ncbi.nlm.nih.gov/37684151/"),
    "久坐": (tr("每 30 分钟走 5 分钟能明显降低血糖；每小时走 1 分钟也能降低血压：Duran 等，2023"),
           "https://www.eurekalert.org/news-releases/975651"),
    "慢呼吸": (tr("每天 5 分钟、呼气长于吸气的呼吸练习能改善情绪：Balban 等，2023"),
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC9873947/"),
    # ---- 睡眠评价 ----
    "睡眠效率": (tr("睡眠质量好的标准包括：在床时间至少 85% 睡着，入睡后清醒不超过 20 分钟；深睡和 REM 的比例没有共识："
             "美国国家睡眠基金会，2017"), "https://pubmed.ncbi.nlm.nih.gov/28346153/"),
    "规律度": (tr("作息越规律，死亡风险越低，关联比睡眠时长更强；6 万名英国中老年人规律指数的中位数是 81：Windred 等，2024"),
            "https://pubmed.ncbi.nlm.nih.gov/37738616/"),
    "分期误差": (tr("消费级手表判断是否睡着较准，判断深睡和 REM 不稳定，受试的两款佳明表现偏差：Chinoy 等，2021"),
             "https://pubmed.ncbi.nlm.nih.gov/33378539/"),
    "晚间运动": (tr("睡前 4 小时以前结束的运动不影响睡眠；越晚、越累，睡得越晚、越短，夜间 HRV 越低：Leota 等，2025，1.5 万人"),
             "https://pubmed.ncbi.nlm.nih.gov/40234380/"),
    "饮酒": (tr("喝酒当晚的恢复程度随酒量下降：少量约低 9 个百分点，中等 24，大量 39：Pietilä 等，2018"),
           "https://pubmed.ncbi.nlm.nih.gov/29549064/"),
    # ---- 恢复 ----
    "HRV 解读": (tr("HRV 要和自己的长期水平比，单日波动大，多日平均更可靠：Plews 等，2013"),
               "https://pubmed.ncbi.nlm.nih.gov/23852425/"),
    "HRV 安排训练": (tr("HRV 偏低就降强度：对成绩的平均提升小且不显著，但没有进步的人更少：Düking 等，2021，8 项研究"),
                 "https://pubmed.ncbi.nlm.nih.gov/34489178/"),
    "生理异常": (tr("静息心率、睡眠等偏离个人平时水平时，可能与感染有关，但不能用来诊断：Quer 等，2021"),
             "https://pubmed.ncbi.nlm.nih.gov/33122860/"),
    "WHOOP 分档": (tr("恢复分和负荷分的分档沿用 WHOOP 公开的说明；它的计算公式没有公开"), "https://developer.whoop.com/docs/whoop-101"),
    "作息时差": (tr("上班日和休息日睡眠中点的差叫社会时差，反映作息和生物钟错开多少：Wittmann 等，2006，501 人"),
             "https://pubmed.ncbi.nlm.nih.gov/16687322/"),
    "压力与睡眠": (tr("49 名学生跟踪一学年：有人是压力大之后睡得少，有人是睡得少之后压力大，有人看不出，因人而异：Vidal Bustamante 等，2024"),
              "https://pubmed.ncbi.nlm.nih.gov/38687600/"),
    # ---- 运动 ----
    "固定强度心率": (tr("同样的强度下心率越低，耐力测试成绩越好，相关系数约 −0.58：Shushan 等，2023，团队项目运动员"),
               "https://pubmed.ncbi.nlm.nih.gov/36964427/"),
    "用力分": (tr("按心率区间加权的训练量，与主观用力程度的相关系数为 0.84；强度特别低或特别高时偏差变大：Borresen 与 Lambert，2008"),
            "https://pubmed.ncbi.nlm.nih.gov/19193951/"),
    "中等强度": (tr("心率储备用到 40%–59% 属于中等强度：美国运动医学会，2011"), "https://pubmed.ncbi.nlm.nih.gov/21694556/"),
    "体能模型": (tr("体能和疲劳模型能解释大部分成绩变化，但参数很不稳定，只适合看趋势：Hellard 等，2006"),
             "https://pubmed.ncbi.nlm.nih.gov/16608765/"),
    "心率储备": (tr("心率高出静息的比例，与耗氧量高出静息的比例基本相等：Swain 与 Leutholtz，1997"),
             "https://pubmed.ncbi.nlm.nih.gov/9139182/"),
    "心率漂移": (tr("8.2 万名业余跑者：马拉松中心率与配速脱节得越少、越晚，成绩越好：Smyth 等，2022"),
             "https://pubmed.ncbi.nlm.nih.gov/35511416/"),
    "单次距离": (tr("单次比过去 30 天最长的一次多跑 10% 以上，受伤率升高：多 10–30% 为 1.64 倍，30–100% 为 1.52 倍，"
             "翻倍以上为 2.28 倍；每周总量的变化没有这种关系：Frandsen 等，2025，5205 名跑者"),
             "https://pmc.ncbi.nlm.nih.gov/articles/PMC12421110/"),
    "活动量": (tr("成人每周 150–300 分钟中等强度或 75–150 分钟高强度活动，另加至少 2 天力量训练：世界卫生组织，2020"),
            "https://pubmed.ncbi.nlm.nih.gov/33239350/"),
    "强度分布": (tr("以轻松为主、少量高强度的练法，提升最大摄氧量略占优，其他成绩与别的练法差不多：Silva Oliveira 等，2024"),
             "https://pubmed.ncbi.nlm.nih.gov/38717713/"),
    "摄氧量误差": (tr("手表估算的最大摄氧量群体平均较准，单个人可能差 10 左右，适合看自己的变化：Molina-Garcia 等，2022"),
              "https://pubmed.ncbi.nlm.nih.gov/35072942/"),
    "心肺体能": (tr("心肺体能每高 1 梅脱（最大摄氧量 3.5），全因死亡风险低约 13%：Kodama 等，2009"),
             "https://pubmed.ncbi.nlm.nih.gov/19454641/"),
    "训练效果": (tr("佳明的定义：2–2.9 保持，3–3.9 提高，4–4.9 明显提高，5 过量"),
             "https://www8.garmin.com/manuals/webhelp/GUID-9183E86B-2399-4CFC-AB50-EAFC6D6ED326/EN-US/"
             "GUID-7275629E-743A-4658-A284-C84F42A66AE5.html"),
}


@dataclass(frozen=True)
class Finding:
    """一条评价。own 表示判断标准里有本程序自己定的数字，没有直接的研究支持。"""

    tone: str  # good / info / warn
    text: str
    why: str = ""  # SOURCES 里的键
    own: bool = False
