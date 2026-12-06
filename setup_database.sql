-- ============================================================
-- 示例 MySQL 数据库创建脚本
-- 用途：创建 nl2sql 库 + 演示表 + 示例数据（供 NL2SQL Agent 查询）
-- 执行：mysql -uroot -p < setup_database.sql
-- ============================================================

CREATE DATABASE IF NOT EXISTS nl2sql DEFAULT CHARACTER SET utf8mb4;
USE nl2sql;

-- 员工表
CREATE TABLE IF NOT EXISTS EMPLOYEES (
    ID INT PRIMARY KEY AUTO_INCREMENT,
    NAME VARCHAR(100) NOT NULL,
    DEPARTMENT VARCHAR(50),
    SALARY DECIMAL(10,2),
    HIRE_DATE DATE,
    EMAIL VARCHAR(100),
    PHONE VARCHAR(20)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 部门表
CREATE TABLE IF NOT EXISTS DEPARTMENTS (
    ID INT PRIMARY KEY AUTO_INCREMENT,
    NAME VARCHAR(50) NOT NULL,
    LOCATION VARCHAR(100),
    BUDGET DECIMAL(15,2)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 项目表
CREATE TABLE IF NOT EXISTS PROJECTS (
    ID INT PRIMARY KEY AUTO_INCREMENT,
    NAME VARCHAR(100) NOT NULL,
    DEPARTMENT_ID INT,
    START_DATE DATE,
    END_DATE DATE,
    STATUS VARCHAR(20),
    BUDGET DECIMAL(15,2),
    FOREIGN KEY (DEPARTMENT_ID) REFERENCES DEPARTMENTS(ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 部门数据
INSERT INTO DEPARTMENTS (ID, NAME, LOCATION, BUDGET) VALUES
(1, 'IT', '北京', 1000000),
(2, 'HR', '上海', 500000),
(3, 'Finance', '深圳', 800000),
(4, 'Marketing', '广州', 600000),
(5, 'Operations', '成都', 700000);

-- 员工数据
INSERT INTO EMPLOYEES (ID, NAME, DEPARTMENT, SALARY, HIRE_DATE, EMAIL, PHONE) VALUES
(1, '张三', 'IT', 12000, '2020-01-15', 'zhangsan@company.com', '13800138001'),
(2, '李四', 'IT', 15000, '2019-05-20', 'lisi@company.com', '13800138002'),
(3, '王五', 'HR', 8000, '2021-03-10', 'wangwu@company.com', '13800138003'),
(4, '赵六', 'Finance', 10000, '2020-08-25', 'zhaoliu@company.com', '13800138004'),
(5, '钱七', 'IT', 18000, '2018-11-30', 'qianqi@company.com', '13800138005'),
(6, '孙八', 'Marketing', 9000, '2021-07-15', 'sunba@company.com', '13800138006'),
(7, '周九', 'Operations', 8500, '2020-12-01', 'zhoujiu@company.com', '13800138007'),
(8, '吴十', 'IT', 14000, '2019-09-20', 'wushi@company.com', '13800138008'),
(9, '郑十一', 'Finance', 11000, '2020-04-10', 'zhengshiyi@company.com', '13800138009'),
(10, '王十二', 'HR', 7500, '2022-02-28', 'wangshier@company.com', '13800138010');

-- 项目数据
INSERT INTO PROJECTS (ID, NAME, DEPARTMENT_ID, START_DATE, END_DATE, STATUS, BUDGET) VALUES
(1, '数字化转型项目', 1, '2023-01-01', '2023-12-31', '进行中', 500000),
(2, '人力资源系统升级', 2, '2023-03-01', '2023-09-30', '已完成', 200000),
(3, '财务审计系统', 3, '2023-06-01', '2024-03-31', '进行中', 300000),
(4, '市场推广活动', 4, '2023-04-01', '2023-10-31', '已完成', 250000),
(5, '运营优化项目', 5, '2023-02-01', '2023-08-31', '已完成', 150000);

-- 视图：员工-部门关联
CREATE OR REPLACE VIEW V_EMPLOYEE_DEPT AS
SELECT e.ID, e.NAME, e.DEPARTMENT, e.SALARY, e.HIRE_DATE,
       d.LOCATION, d.BUDGET AS DEPT_BUDGET
FROM EMPLOYEES e
LEFT JOIN DEPARTMENTS d ON e.DEPARTMENT = d.NAME;

-- 视图：部门统计
CREATE OR REPLACE VIEW V_DEPARTMENT_STATS AS
SELECT d.ID, d.NAME, d.LOCATION, d.BUDGET,
       COUNT(e.ID) AS EMP_COUNT, AVG(e.SALARY) AS AVG_SALARY
FROM DEPARTMENTS d
LEFT JOIN EMPLOYEES e ON d.NAME = e.DEPARTMENT
GROUP BY d.ID, d.NAME, d.LOCATION, d.BUDGET;
