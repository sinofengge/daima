import sys
sys.path.insert(0, 'C:/Users/28233/Desktop/daima')
from app import app, db
from models import User

with app.test_client() as client:
    with app.app_context():
        # Test login
        response = client.post('/login', data={
            'username': 'fengge',
            'password': '123456'
        }, follow_redirects=True)
        
        print("Status:", response.status_code)
        text = response.get_data(as_text=True)
        if '登录成功' in text or 'success' in text.lower():
            print("LOGIN SUCCESS!")
        elif '错误' in text or '失败' in text:
            print("LOGIN FAILED - check the flash message")
            # Find flash message
            import re
            flashes = re.findall(r'alert-(?:danger|warning)[^>]*>([^<]+)', text)
            print("Flash messages:", flashes)
        else:
            print("Unknown result")
            # Check if we're at index (logged in)
            if 'logout' in text.lower() or 'dashboard' in text.lower():
                print("Probably logged in, got dashboard/index page")
            else:
                print("Not logged in")
                print("Response snippet:", text[:500])
