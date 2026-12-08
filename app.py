import os
from flask import Flask, render_template

app = Flask(__name__)

@app.route('/')
def home():
    return render_template('index.html') # 負責把前端頁面丟給使用者

# 建議補上這段，讓本地測試與雲端 Render 都能正常抓到對應的 Port
if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
