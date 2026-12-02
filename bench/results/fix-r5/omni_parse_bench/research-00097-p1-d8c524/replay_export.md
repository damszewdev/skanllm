---
title: "research-00097-p1-d8c524"
lang: "pl"
---
# page.png

## Spis treści

- [软件安全漏洞检测技术](#flow-0) — str. 1
  - [Survey of Software Vulnerability Detection Techniques](#flow-1) — str. 1
  - [1 引 言](#flow-2) — str. 1

# 软件安全漏洞检测技术

李舟军1) 张俊贤1) 廖湘科2) 马金鑫1)

1. (北京航空航天大学计算机学院 北京 100191)

2. (国防科学技术大学计算机学院 长沙 410073)

**摘 要** 软件安全漏洞检测技术是提高软件质量和安全性、减少软件安全漏洞的重要方法和基本手段，受到学术界和工业界的广泛关注和高度重视，其主要途径包括软件测试、程序分析、模型检验与符号执行等。近年来，综合利用多种研究方法和技术手段来检测软件安全漏洞已成为软件安全领域的研究热点。文中首先回顾了程序分析与软件安全漏洞检测的基本概念、核心问题和传统手段。然后重点介绍该领域的最新进展，主要包括轻量级动态符号执行、自动化白盒模糊测试以及其实现技术和相应的工具。最后，指出了其所面临的挑战和发展趋势。

**关键词** 安全漏洞;静态分析;动态分析;符号执行;白盒测试

中国法分类号 TP309 DOI 号 10.3724/SP.J.1016.2015.00717

## Survey of Software Vulnerability Detection Techniques

LI Zhou-Jun1) ZHANG Jun-Xian1) LIAO Xiang-Ke2) MA Jin-Xin1)

1. (School of Computer Science and Engineering, Beihang University, Beijing 100191)

2. (School of Computer, National University of Defense Technology, Changsha 410073)

**Abstract** Software vulnerability detection is one of the most important methods to improve software quality and is the key to insuring software security, which leads grant concerns from researcher and industry. Its main content includes software testing, program analysis, model checking and symbolic execution etc. In recent decade years, how to utilize various classic methods synthetically to detect software vulnerability holes is becoming a new hot research direction. This paper reviews the basic concepts, key challenges and some classic solutions of software vulnerability detection, and beyond this, it tries to introduce some new promising improvement in this research area, including lightweight dynamic symbolic execution, automatic white-box fuzz testing, their implementation technologies and corresponding tools. In the last, it provides here a survey of some key challenges and new research trends in future research work.

**Keywords** software vulnerability; static analysis; dynamic analysis; symbolic execution; white box testing

## 1 引 言

软件质量是软件产品的生命线，由于不合理的

设计和软件开发人员的疏忽而引入的软件缺陷是致使软件品质下降的根源。软件缺陷导致软件运行时失效，软件故障的频发会带来极大危害。以美国为例，软件故障每年造成几十亿美金的经济损失[1]，严

收稿日期:2014-02-18;最终修改稿收到日期:2014-10-31。本课题得到国家自然科学基金(61170189,61370126,90718017,60973105)、高等学校博士学科点专项科研基金(20111102130003)资助。李舟军，男，1963 年生，博士，教授，博士生导师，主要研究领域为形式化方法与技术、网络与信息安全技术、数据挖掘。E-mail: lizj@buaa.edu.cn。张俊贤，男，1981 年生，博士研究生，主要研究方向为信息安全、程序分析。廖湘科，男，1963 年生，硕士、教授，博士生导师，主要研究领域为并行与分布式操作系统、安全操作系统。马金鑫，男，1986 年生，博士研究生，主要研究方向为信息安全、程序分析。
