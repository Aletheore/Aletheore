for _, row in frame.iterrows():  # ruleid: python-row-wise-dataframe
    consume(row)

frame.apply(normalize_row, axis=1)  # ruleid: python-row-wise-dataframe

frame["total"] = frame["price"] * frame["quantity"]
