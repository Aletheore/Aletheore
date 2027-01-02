-- ruleid-next-line: sql-injection-dynamic-sql-execute-immediate-hint
EXECUTE IMMEDIATE 'SELECT * FROM users WHERE name = '
    || p_name;
-- ok: sql-injection-dynamic-sql-execute-immediate-hint
EXECUTE IMMEDIATE 'SELECT * FROM users WHERE name = :name' USING p_name;

-- ruleid-next-line: sql-injection-dynamic-sql-exec-concat-hint
EXEC('SELECT * FROM users WHERE name = '''
    + @name + '''');
-- ok: sql-injection-dynamic-sql-exec-concat-hint
EXEC sp_executesql @stmt, N'@name nvarchar(50)', @name = @name;

PREPARE stmt FROM CONCAT( -- ruleid: sql-injection-dynamic-sql-prepare-concat-hint
    'SELECT * FROM users WHERE name = ', @name);
-- ok: sql-injection-dynamic-sql-prepare-concat-hint
PREPARE stmt FROM 'SELECT * FROM users WHERE name = ?';
