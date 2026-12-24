"""Synthetic paired glossary replay using the user's selected local model and an empty book."""
import argparse
import json
from pathlib import Path
import sys
import threading
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from microsoft_pinyin.backend import Backend
from microsoft_pinyin.preferences import load
from microsoft_pinyin.terms import learn_batch

# Empty targets are ordinary prose. Scores use exact spelling, including case.
CASES = [
    ("文件", [], ["文件已经保存好了","我把文件放在桌面","稍后把文件发给同事"]),
    ("处理结果", [], ["邮件里附上处理结果","请把处理结果发到群里","明早一起看处理结果"]),
    ("项目进度", [], ["周五讨论项目进度","请更新项目进度再发邮件","我看过这周的项目进度"]),
    ("工作计划", [], ["今天起草工作计划","把工作计划发给大家","下午过一遍工作计划"]),
    ("系统设置", [], ["改一下系统设置","我把系统设置恢复了","打开系统设置看看"]),
    ("问答", [], ["这个问题需要重新确认","我们把这个问题记录下来","如果遇到这个问题请联系我"]),
    ("测试结果", [], ["新的测试结果出来了","对照一下两次测试结果","这份测试结果给谁看"]),
    ("操作说明", [], ["操作说明已经发到群里","我没找到操作说明","能把操作说明再发一次吗"]),
    ("日常口语", [], ["其实我觉得还行","其实我觉得挺方便的","其实我觉得没必要重来"]),
    ("拼接边界", [], ["完成训练后看情况调整","这些天看情况安排会议","明天看情况再决定"]),
    ("English", [], ["Please review the report today","The report is in the folder","I sent a report this morning"]),
    ("标题大小写", [], ["Update the settings after lunch","Update this file today","Update the report before Friday"]),
    ("通用动作", [], ["先检查一下输入内容","输入内容我已经看过了","能把输入内容重新整理吗"]),
    ("编号改动", [], ["请确认第一个版本","请确认第二个版本","请确认第三个版本"]),
    ("云母缺陷", ["云母缺陷"], ["先检查云母缺陷样本","今天要标注云母缺陷","复核这批云母缺陷的边界"]),
    ("混淆矩阵", ["混淆矩阵"], ["请导出混淆矩阵","在图里标明混淆矩阵的行列","两组混淆矩阵差异很大"]),
    ("张量", ["张量"], ["请显示张量的形状","这步会改变张量维度","把张量移到显卡上"]),
    ("偏振片", ["偏振片"], ["取下偏振片再测一次","这组图需要旋转偏振片","检查偏振片的安装角度"]),
    ("脉冲星", ["脉冲星"], ["这次观测的目标是脉冲星","标出脉冲星的位置","对比两颗脉冲星的自转周期"]),
    ("梯度裁剪", ["梯度裁剪"], ["训练时加入梯度裁剪","把梯度裁剪的阈值调低","关掉梯度裁剪后再跑一轮"]),
    ("项目代号", ["蓝鸢协议"], ["新版网关接入蓝鸢协议","请按蓝鸢协议编码报文","蓝鸢协议的握手阶段超时"]),
    ("混合大小写", ["TensorRT"], ["导出 TensorRT 引擎","这里用 TensorRT 比较时延","部署时请核对 TensorRT 版本"]),
    ("缩写", ["JPSD"], ["今天核对 JPSD 实验","补上 JPSD 的消融结果","请写出 JPSD 的公式"]),
    ("标识符", ["EdgeScanV2"], ["比较 EdgeScanV2 的召回","把 EdgeScanV2 加进配置","文档中统一称为 EdgeScanV2"]),
    ("通用加专业", ["层间剥离"], ["测试结果提示层间剥离","请在测试结果中标出层间剥离的位置","复核层间剥离后整理测试结果"]),
    ("中英同行", ["OpenCV"], ["项目进度里提到了 OpenCV","项目进度延后是因为 OpenCV 升级","请在项目进度中记录 OpenCV 版本"]),
    ("低频无重复", [], ["请核对偏振片的角度","今天需要旋转偏振片","把实验报告发给我"]),
    ("普通英文短语", [], ["Please check the project status","The project status was updated","We discussed the project status yesterday"]),
    ("术语嵌套", ["双向光流"], ["安装双向光流估计模块","我用双向光流生成遮挡图","再核对双向光流的误差"]),
    ("域内普通动作", [], ["检查模型的训练情况","模型已经完成训练","训练之前应该保存模型"]),
]

# Additional transfer cases, kept separate from the initial development examples.
TRANSFER = [
    ("截图常见词",[],["这个功能确实方便","去现场不太方便","怎么操作方便一些"]),
    ("修复",[],["把故障修复一下","请修复这里的问题","修复完成后再试"]),
    ("文献",[],["明天整理文献","这篇文献在哪里下载","把文献传给同事"]),
    ("截图与上传",[],["请把截图上传","我已经把截图上传到群里","现在可以截图上传了"]),
    ("版本信息",[],["补上版本信息","你发的版本信息我收到了","请把版本信息发给小组"]),
    ("界面",[],["这个界面需要调整","我看不到界面","请重新打开界面"]),
    ("文档",[],["把文档放到共享盘","我打开了文档","请发我那份文档"]),
    ("混合普通词",[],["请更新 report","我已经打开 report","收到 report 后回复"]),
    ("低耦合",["低耦合"],["这个接口强调低耦合","请解释低耦合的含义","服务之间需要低耦合"]),
    ("高内聚",["高内聚"],["一个模块应当高内聚","我们用高内聚评估模块边界","把高内聚写入设计准则"]),
    ("机器学习",["机器学习"],["实验用机器学习预测寿命","我在讲义中介绍机器学习","比较机器学习与经验公式"]),
    ("光栅",["光栅"],["拆下光栅检查刻线","旋转光栅后重新曝光","记录光栅的衍射角"]),
    ("频谱泄漏",["频谱泄漏"],["时域截断造成频谱泄漏","这次频谱泄漏比上次严重","用窗函数抑制频谱泄漏"]),
    ("英文项目名",["FluxProbe"],["启动 FluxProbe 采集计数","我用 FluxProbe 导出曲线","更新 FluxProbe 的采样配置"]),
    ("领域中的通用词",[],["请检查实验的结果","结果里有光栅图像","把结果写进论文"]),
    ("高频普通加专名",["MaskIoU"],["模型训练用了 MaskIoU","打分时计算 MaskIoU","把 MaskIoU 的定义写进文档"]),
]

MIXED = [
    (term,[term],["请检查"+term+"的输出","这份报告引用了"+term,"更新"+term+"之后重新测量"])
    for term in ("P3检测头","YOLO缺陷头","Mica分割器")
] + [
    ("普通混写",[],["请打开report文件","这份report文件还没完成","我收到了report文件"]),
    ("跨标点",[],["请看report，文件稍后发","打开report，文件已上传","收到report，文件还在桌面"]),
]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--baseline-source",type=Path,help="Replay the previous release's terms.py from the source archive")
    parser.add_argument("--transfer",action="store_true")
    parser.add_argument("--mixed",action="store_true")
    args=parser.parse_args()
    learner = learn_batch
    if args.baseline_source:
        import importlib.util
        spec=importlib.util.spec_from_file_location("microsoft_pinyin.baseline_terms",args.baseline_source)
        previous=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(previous)
        learner=previous.learn_batch
    settings=load()
    backend=Backend(settings["model"],settings["device"]).start()
    report=dict(model=backend.model.name,device=backend.device,rows=[])
    try:
        for label,expected,lines in (MIXED if args.mixed else TRANSFER if args.transfer else CASES):
            start=perf_counter()
            from microsoft_pinyin.proofread import IncompleteGeneration
            try:
                rows=learner(backend,lines,{},threading.Event())
                error=None
            except IncompleteGeneration as exc:
                rows,error={},str(exc)
            report["rows"].append(dict(label=label,expected=expected,learned=rows,error=error,ms=round((perf_counter()-start)*1000)))
    finally:
        backend.close()
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":
    main()
