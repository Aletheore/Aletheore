for table in self.alias_map:
    if self.select[0][0].target.model == parent_model or table in self.from_clause:
        continue
