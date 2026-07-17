def calculate_bmi(height_cm: float, weight_kg: float) -> float:
    """
    计算BMI值
    :param height_cm: 身高，单位厘米
    :param weight_kg: 体重，单位公斤
    :return: BMI数值
    """
    # 防除零、非法身高体重校验
    if height_cm <= 0 or weight_kg <= 0:
        raise ValueError("身高、体重必须是大于0的正数")

    # 厘米转米
    height_m = height_cm / 100
    bmi = weight_kg / (height_m ** 2)
    return round(bmi, 2)


def classify_bmi(bmi: float) -> str:
    """
    根据中国成人标准对BMI分级
    :param bmi: 计算得到的BMI数值
    :return: 体型分类文字：偏瘦 / 正常 / 超重 / 肥胖
    """
    if bmi < 18.5:
        return "偏瘦"
    elif 18.5 <= bmi <= 23.9:
        return "正常"
    elif 24.0 <= bmi <= 27.9:
        return "超重"
    else:  # >= 28.0
        return "肥胖"


