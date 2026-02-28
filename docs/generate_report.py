import os
import re
from diagrams import Diagram, Edge
from diagrams.custom import Custom
from diagrams.aws.compute import EC2
from diagrams.aws.database import RDS
from diagrams.aws.analytics import Kinesis
from diagrams.onprem.client import Users
from diagrams.onprem.database import PostgreSQL
from diagrams.onprem.inmemory import Redis
from diagrams.onprem.queue import Kafka
from diagrams.programming.language import Python
from diagrams.generic.blank import Blank

# For Mermaid.js output
ARCH_MERMAID = '''
flowchart LR
    User((User)) --> DragonEar((DragonEar))
    DragonEar --> EventBus((EventBus))
    EventBus --> Agent((CognitiveAgent))
    EventBus --> PersonaDB((PersonaDB))
    EventBus --> Automation((Automation))
'''

def count_lines_of_code(root_dir):
    total = 0
    for subdir, _, files in os.walk(root_dir):
        for f in files:
            if f.endswith('.py'):
                with open(os.path.join(subdir, f)) as file:
                    total += sum(1 for _ in file)
    return total

def count_sql_tables(sql_path):
    with open(sql_path) as f:
        sql = f.read()
    return len(re.findall(r'CREATE TABLE', sql, re.IGNORECASE))

def count_qdrant_vectors():
    # Placeholder: In real system, connect to Qdrant and count entries
    return 42

def update_latex_report(tex_path, loc, tables, vectors, mermaid):
    with open(tex_path, 'r') as f:
        lines = f.readlines()
    with open(tex_path, 'w') as f:
        for line in lines:
            f.write(line)
            if '%% SYSTEM_ARCHITECTURE_METRICS' in line:
                f.write(f"\\textbf{{Lines of Code}}: {loc}\\\\\n")
                f.write(f"\\textbf{{SQL Tables}}: {tables}\\\\\n")
                f.write(f"\\textbf{{Qdrant Vectors}}: {vectors}\\\\\n")
                f.write(f"\\begin{{verbatim}}\n{mermaid}\n\\end{{verbatim}}\n")

def main():
    root_dir = os.path.dirname(os.path.dirname(__file__))
    loc = count_lines_of_code(root_dir)
    tables = count_sql_tables(os.path.join(root_dir, 'db', 'init.sql'))
    vectors = count_qdrant_vectors()
    tex_path = os.path.join(root_dir, 'docs', 'report.tex')
    update_latex_report(tex_path, loc, tables, vectors, ARCH_MERMAID)
    with Diagram("AI Secretary Architecture", show=False):
        user = Users("User")
        dragon = Custom("DragonEar", "./dragon.png")
        eventbus = Kafka("EventBus")
        agent = Python("CognitiveAgent")
        persona = PostgreSQL("PersonaDB")
        automation = EC2("Automation")
        user >> dragon >> eventbus >> agent
        eventbus >> persona
        eventbus >> automation

if __name__ == "__main__":
    main()
