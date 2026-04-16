"""股票实体提取模块 - 从文本中识别股票代码"""
import re
from typing import Optional

import pandas as pd


# 6位数字股票代码正则（排除明显的日期、价格等）
STOCK_CODE_PATTERN = re.compile(r'\b(\d{6})\b')


def _is_likely_stock_code(code: str, stock_codes: set) -> bool:
    """判断6位数字是否可能是股票代码
    
    策略：
    1. 如果在已知股票代码列表中 → 是
    2. 否则检查常见非股票模式（日期、邮编等）
    """
    if code in stock_codes:
        return True
    
    # 排除明显非股票的模式
    # 日期相关：月日组合如 0401-0415
    if _looks_like_date(code):
        return False
    
    return False


def _looks_like_date(code: str) -> bool:
    """检查是否像日期（月日组合）"""
    if len(code) != 6:
        return False
    # 0401-1231 范围内的可能是日期
    try:
        month = int(code[:2])
        day = int(code[2:])
        if 1 <= month <= 12 and 1 <= day <= 31:
            return True
    except ValueError:
        pass
    return False


def extract_stock_codes(text: str, stock_df: Optional[pd.DataFrame] = None) -> list[str]:
    """从文本中提取股票代码
    
    Args:
        text: 输入文本
        stock_df: 股票列表 DataFrame，包含 code 和 name 列
        
    Returns:
        股票代码列表（去重）
    """
    if not text:
        return []
    
    codes = set()
    
    # 策略1: 正则匹配6位数字
    for match in STOCK_CODE_PATTERN.findall(text):
        # 排除特殊前缀（创业板 300、科创板 688 等开头是合法的）
        # 但排除 000001 可能在日期中
        codes.add(match)
    
    # 策略2: 匹配股票名称（包括简称）
    if stock_df is not None:
        for _, row in stock_df.iterrows():
            name = row.get('name', '')
            code = row.get('code', '')
            if name and code and len(name) >= 2:
                # 精确匹配
                if name in text:
                    codes.add(code)
                # 匹配简称（去掉"股份"、"A股"等后缀）
                short_names = [name]
                for suffix in ['股份', 'A股', 'B股', '集团', '公司']:
                    if name.endswith(suffix):
                        short_names.append(name[:-len(suffix)])
                for sn in short_names:
                    if sn in text:
                        codes.add(code)
                        break
    
    return sorted(list(codes))


def extract_stock_codes_advanced(text: str, stock_df: Optional[pd.DataFrame] = None) -> dict:
    """高级提取 - 返回匹配类型和代码
    
    Returns:
        dict with keys:
            - exact_codes: 直接匹配到的代码
            - name_codes: 通过名称匹配到的代码
            - all: 去重后的完整列表
    """
    if not text:
        return {"exact_codes": [], "name_codes": [], "all": []}
    
    exact_codes = set()
    name_codes = set()
    
    # 策略1: 精确匹配代码（如 "600519"）
    for match in STOCK_CODE_PATTERN.findall(text):
        exact_codes.add(match)
    
    # 策略2: 匹配股票名称
    if stock_df is not None:
        for _, row in stock_df.iterrows():
            name = row.get('name', '')
            code = row.get('code', '')
            if name and code and len(name) >= 2:
                if name in text:
                    name_codes.add(code)
    
    all_codes = exact_codes | name_codes
    
    return {
        "exact_codes": sorted(list(exact_codes)),
        "name_codes": sorted(list(name_codes)),
        "all": sorted(list(all_codes))
    }


if __name__ == "__main__":
    # 测试
    test_text = """
    今天茅台（600519）涨停了！贵州茅台的股价再创新高。
    同时，宁德时代（300750）也大涨8%。
    注意到 20250415 这个日期，还有 000001 平安银行。
    白酒龙头贵州茅台近期表现强势。
    """
    
    # 模拟股票列表
    stocks = pd.DataFrame({
        'code': ['600519', '300750', '000001', '000002'],
        'name': ['贵州茅台', '宁德时代', '平安银行', '万科A']
    })
    
    print("=== 测试 extract_stock_codes ===")
    codes = extract_stock_codes(test_text, stocks)
    print(f"提取到的股票代码: {codes}")
    
    print("\n=== 测试 extract_stock_codes_advanced ===")
    result = extract_stock_codes_advanced(test_text, stocks)
    print(f"精确匹配: {result['exact_codes']}")
    print(f"名称匹配: {result['name_codes']}")
    print(f"合计: {result['all']}")
