from fastapi import FastAPI, File, UploadFile, Form, Request, HTTPException
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
import base64
import requests
import io
import random
import time
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from PIL import Image
from dotenv import load_dotenv
import os
import logging
from starlette.middleware.sessions import SessionMiddleware


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


load_dotenv()

app = FastAPI()

app.add_middleware(SessionMiddleware, secret_key=os.getenv("SESSION_SECRET", "medical-copilot-secret-key-change-in-production"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GMAIL_ADDRESS = os.getenv("GMAIL_ADDRESS")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD")

if not GROQ_API_KEY:
    logger.error("GROQ_API_KEY is not set. Please add it to your Vercel Environment Variables.")
    # We don't raise ValueError here to prevent the function from crashing on startup, 
    # but features using the key will fail gracefully via the API response.

if not GMAIL_ADDRESS or not GMAIL_APP_PASSWORD:
    logger.warning("GMAIL_ADDRESS or GMAIL_APP_PASSWORD not set — OTP emails will NOT be sent.")

# In-memory OTP store: { email: { "otp": "123456", "expires": timestamp } }
otp_store = {}

OTP_EXPIRY_SECONDS = 300  # 5 minutes


def send_otp_email(to_email: str, otp: str):
    """Send the OTP code to the user's email via Gmail SMTP."""
    if not GMAIL_ADDRESS or not GMAIL_APP_PASSWORD:
        logger.warning(f"[OTP] Gmail not configured — OTP for {to_email}: {otp}")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Your Medical Copilot verification code: {otp}"
    msg["From"] = f"Medical Copilot <{GMAIL_ADDRESS}>"
    msg["To"] = to_email

    html_body = f"""\
    <div style="font-family:'Inter',Arial,sans-serif;max-width:480px;margin:0 auto;
                padding:32px;background:#1e1b4b;border-radius:16px;color:#e2e8f0;">
        <div style="text-align:center;margin-bottom:24px;">
            <span style="font-size:40px;">🩺</span>
            <h2 style="margin:8px 0 0;color:#c4b5fd;">Medical Copilot</h2>
        </div>
        <p style="margin:0 0 16px;">Hi there,</p>
        <p style="margin:0 0 24px;">Use the following code to verify your identity:</p>
        <div style="text-align:center;background:#0f172a;border-radius:12px;
                    padding:20px;margin-bottom:24px;">
            <span style="font-size:32px;font-weight:700;letter-spacing:8px;color:#a78bfa;">
                {otp}
            </span>
        </div>
        <p style="margin:0 0 8px;font-size:13px;color:#94a3b8;">
            This code expires in 5 minutes. If you didn't request this, please ignore this email.
        </p>
    </div>
    """

    msg.attach(MIMEText(html_body, "html"))

    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(GMAIL_ADDRESS, GMAIL_APP_PASSWORD)
            server.sendmail(GMAIL_ADDRESS, to_email, msg.as_string())
        logger.info(f"[OTP] Email sent to {to_email}")
    except Exception as e:
        logger.error(f"[OTP] Failed to send email to {to_email}: {e}")
        raise


def generate_otp():
    return str(random.randint(100000, 999999))


def is_authenticated(request: Request) -> bool:
    return request.session.get("authenticated", False)


# ─── Auth Routes ───

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if is_authenticated(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request})


@app.post("/send-otp")
async def send_otp(request: Request):
    body = await request.json()
    email = body.get("email", "").strip()

    if not email:
        raise HTTPException(status_code=400, detail="Email is required")

    otp = generate_otp()
    otp_store[email] = {
        "otp": otp,
        "expires": time.time() + OTP_EXPIRY_SECONDS
    }

    try:
        send_otp_email(email, otp)
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to send OTP email. Please try again.")

    return JSONResponse({"message": "OTP sent successfully"})


@app.get("/verify-otp", response_class=HTMLResponse)
async def verify_otp_page(request: Request):
    if is_authenticated(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("otp.html", {"request": request})


@app.post("/verify-otp")
async def verify_otp(request: Request):
    body = await request.json()
    email = body.get("email", "").strip()
    otp = body.get("otp", "").strip()

    if not email or not otp:
        raise HTTPException(status_code=400, detail="Email and OTP are required")

    stored = otp_store.get(email)

    if not stored:
        raise HTTPException(status_code=400, detail="No OTP found for this email. Please request a new one.")

    if time.time() > stored["expires"]:
        del otp_store[email]
        raise HTTPException(status_code=400, detail="OTP has expired. Please request a new one.")

    if stored["otp"] != otp:
        raise HTTPException(status_code=400, detail="Invalid OTP. Please try again.")

    # OTP valid — create session
    del otp_store[email]
    request.session["authenticated"] = True
    request.session["email"] = email

    return JSONResponse({"message": "Verified successfully"})


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=302)


# ─── Protected Routes ───

@app.get("/", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("dashboard.html", {"request": request})

@app.get("/query", response_class=HTMLResponse)
async def query_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/compare", response_class=HTMLResponse)
async def compare_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("compare.html", {"request": request})

@app.get("/wallet", response_class=HTMLResponse)
async def wallet_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("wallet.html", {"request": request, "records": MOCK_MEDICAL_RECORDS})

@app.get("/simplify", response_class=HTMLResponse)
async def simplify_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("simplify.html", {"request": request})

@app.post("/api/simplify")
async def simplify_document(request: Request, image: UploadFile = File(...), description: str = Form(default="")):
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        image_content = await image.read()
        if not image_content:
            raise HTTPException(status_code=400, detail="Empty image file uploaded")
        
        encoded_image = base64.b64encode(image_content).decode("utf-8")
        Image.open(io.BytesIO(image_content)).verify()

        # Check for mock
        if "[MOCK]" in description:
            mock_result = """### Simplified Document Analysis

**What is this report?**
This is a Comprehensive Metabolic Panel, a standard blood test that checks your blood sugar (glucose), cholesterol levels, and vitamin D.

**Key Findings:**

*   🚨 **Fasting Blood Sugar (108 mg/dL):** This is **above normal** (normal is under 100). This puts you in the pre-diabetic range, meaning your body is struggling slightly to process sugars.
*   🚨 **HbA1c (5.8%):** This is **above normal** (normal is under 5.7%). This confirms the higher blood sugar trend over the last 3 months.
*   🚨 **LDL Cholesterol (120 mg/dL):** This is **above normal** (normal is under 100). This is the "bad" cholesterol that can build up in arteries.
*   🚨 **Triglycerides (165 mg/dL):** This is **above normal** (normal is under 150). These are fats in the blood often elevated by excess carbohydrates or calories.
*   ✅ **Total Cholesterol (195 mg/dL):** This is **normal** (under 200 is good).
*   ✅ **Vitamin D (32 ng/mL):** This is **normal** (between 30-100 is healthy). You are NOT deficient in Vitamin D based on this test.

**Summary:**
While your Vitamin D and overall Total Cholesterol are strictly in the healthy range, the report flags early warning signs for pre-diabetes (elevated fasting sugar and HbA1c) and slightly elevated bad cholesterol (LDL) and blood fats (Triglycerides).

*Note: This is an AI-generated simplification. Always consult your doctor for medical advice.*"""
            return JSONResponse(status_code=200, content={"summary": mock_result})

        detailed_prompt = (
            f"You are a helpful medical assistant. The user has uploaded a medical document with the following description: '{description}'.\n"
            f"Please simplify the text in this document for a layperson to understand. Clearly state what the document is saying, highlight any levels that are above or below normal, and mention if there is a deficiency of something."
        )

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": detailed_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_image}"}}
                ]
            }
        ]

        response = requests.post(
            GROQ_API_URL,
            json={
                "model": "meta-llama/llama-4-scout-17b-16e-instruct",
                "messages": messages,
                "max_tokens": 1500
            },
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json"
            },
            timeout=45
        )

        if response.status_code == 200:
            result = response.json()
            answer = result["choices"][0]["message"]["content"]
            return JSONResponse(status_code=200, content={"summary": answer})
        else:
            logger.error(f"Error from Groq API: {response.status_code} - {response.text}")
            raise HTTPException(status_code=response.status_code, detail="Failed to analyze image through API.")

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Unexpected error in simplify api: {str(e)}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")

# Mock Database for Medical Records Detailed View
MOCK_MEDICAL_RECORDS = {
    1: {
        "title": "dandruff check up",
        "date": "04-03-2026",
        "clinic": "Dermatology Clinic",
        "doctor": "Dr. Sarah Jenkins",
        "icon": "fas fa-file-medical",
        "color_gradient": "from-blue-500 to-indigo-600",
        "results": [
            {"label": "Diagnosis", "value": "Seborrheic Dermatitis", "subtext": "Mild severity"}
        ],
        "medicines": [
            {"name": "Ketoconazole 2% Shampoo", "instructions": "Apply twice a week on wet scalp. Leave for 5 minutes before rinsing."},
            {"name": "Salicylic Acid Scalp Serum", "instructions": "Apply 3 drops every night on affected areas."}
        ],
        "notes": "Patient reports mild itching. Re-evaluate in 4 weeks."
    },
    2: {
        "title": "blood sugar test",
        "date": "24-01-2026",
        "clinic": "Pathology Lab",
        "doctor": "Dr. Robert Chen",
        "icon": "fas fa-vial",
        "color_gradient": "from-red-500 to-pink-600",
        "results": [
            {"label": "Fasting Blood Sugar", "value": "110 mg/dL", "subtext": "High (Pre-diabetic range)"},
            {"label": "HbA1c", "value": "5.9%", "subtext": "Pre-diabetic limit"}
        ],
        "medicines": [
            {"name": "Metformin 500mg", "instructions": "Take once daily after dinner."},
            {"name": "Vitamin D3 60K", "instructions": "Take once a week."}
        ],
        "notes": "Advised to lower simple carbohydrate intake and start 30 mins cardiovascular exercise daily."
    },
    3: {
        "title": "blood sugar test",
        "date": "5-10-2025",
        "clinic": "Pathology Lab",
        "doctor": "Dr. Robert Chen",
        "icon": "fas fa-vial",
        "color_gradient": "from-red-500 to-pink-600",
        "results": [
            {"label": "Fasting Blood Sugar", "value": "102 mg/dL", "subtext": "Borderline High"}
        ],
        "medicines": [
            {"name": "No Prescription Medicines", "instructions": "Lifestyle modifications recommended."}
        ],
        "notes": "Patient advised to monitor sugar levels periodically. Follow-up test recommended in 3 months."
    }
}

@app.get("/wallet/add", response_class=HTMLResponse)
async def wallet_add_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    
    default_types = {"dandruff check up", "blood sugar test", "new"}
    custom_types = set()
    for rec in MOCK_MEDICAL_RECORDS.values():
        title = rec.get("title")
        if title and title.lower() not in default_types:
            custom_types.add(title)
            
    return templates.TemplateResponse("add_record.html", {
        "request": request, 
        "custom_types": sorted(list(custom_types))
    })

@app.post("/api/wallet/add")
async def add_wallet_record(
    request: Request,
    record_type: str = Form(...),
    date: str = Form(...),
    doctor: str = Form(...),
    clinic: str = Form(...),
    sugar_value: str = Form(None),
    custom_record_type: str = Form(None),
    email: str = Form(None)
):
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    if record_type == "new" and custom_record_type:
        record_type = custom_record_type

    
    # Format the date from YYYY-MM-DD to DD-MM-YYYY to match our mock db
    from datetime import datetime
    try:
        parsed_date = datetime.strptime(date, "%Y-%m-%d")
        formatted_date = parsed_date.strftime("%d-%m-%Y")
    except ValueError:
        formatted_date = date

    # Generate new ID
    new_id = max(MOCK_MEDICAL_RECORDS.keys()) + 1 if MOCK_MEDICAL_RECORDS else 1
    
    # Set icon and styling based on type
    if record_type == "blood sugar test":
        icon = "fas fa-vial"
        color_grad = "from-red-500 to-pink-600"
        results = [{"label": "Fasting Blood Sugar", "value": f"{sugar_value} mg/dL", "subtext": "Newly logged"}] if sugar_value else []
        meds = [{"name": "Awaiting Doctor Review", "instructions": "Please consult a physician for new readings."}]
    elif record_type == "dandruff check up":
        icon = "fas fa-file-medical"
        color_grad = "from-blue-500 to-indigo-600"
        results = [{"label": "Diagnosis", "value": "Pending", "subtext": "-"}]
        meds = [{"name": "Awaiting Doctor Review", "instructions": "Please consult a physician."}]
    else:
        icon = "fas fa-clipboard-list"
        color_grad = "from-green-500 to-emerald-600"
        results = []
        meds = []

    MOCK_MEDICAL_RECORDS[new_id] = {
        "title": record_type,
        "date": formatted_date,
        "clinic": clinic,
        "doctor": doctor,
        "email": email,
        "icon": icon,
        "color_gradient": color_grad,
        "results": results,
        "medicines": meds,
        "notes": "User imported record."
    }
    
    return RedirectResponse(url="/wallet", status_code=302)

@app.get("/wallet/{record_id}", response_class=HTMLResponse)
async def wallet_detail_page(request: Request, record_id: int):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    
    # Fetch mock data
    record = MOCK_MEDICAL_RECORDS.get(record_id)
    if not record:
        return RedirectResponse(url="/wallet", status_code=302)
        
    return templates.TemplateResponse("wallet_detail.html", {"request": request, "record": record})

@app.get("/timeline", response_class=HTMLResponse)
async def timeline_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("timeline.html", {"request": request})

@app.get("/api/timeline_data")
async def get_timeline_data(request: Request):
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    # Extract data from MOCK_MEDICAL_RECORDS
    timeline_points = []
    
    for record_id, record in MOCK_MEDICAL_RECORDS.items():
        if record.get("title") == "blood sugar test" or any(r.get("label") == "Fasting Blood Sugar" for r in record.get("results", [])):
            # Find the fasting blood sugar value
            for result in record.get("results", []):
                if result.get("label") == "Fasting Blood Sugar":
                    # Extract numeric value from string (e.g. "110 mg/dL" -> 110)
                    val_str = result.get("value", "")
                    numeric_val = int("".join(filter(str.isdigit, val_str)))
                    
                    # Store date and value
                    timeline_points.append({
                        "date": record.get("date"),
                        "value": numeric_val
                    })
                    break
    
    # Sort points chronologically (assuming DD-MM-YYYY format in mock)
    from datetime import datetime
    timeline_points.sort(key=lambda x: datetime.strptime(x["date"], "%d-%m-%Y"))
    
    labels = [p["date"] for p in timeline_points]
    data = [p["value"] for p in timeline_points]
    
    return JSONResponse({
        "labels": labels,
        "data": data,
        "normal_limit": 100
    })

@app.post("/upload_and_query")
async def upload_and_query(request: Request, image: UploadFile = File(...), query: str = Form(...)):
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        image_content = await image.read()
        if not image_content:
            raise HTTPException(status_code=400, detail="Empty file")
        
        encoded_image = base64.b64encode(image_content).decode("utf-8")

        try:
            img = Image.open(io.BytesIO(image_content))
            img.verify()
        except Exception as e:
            logger.error(f"Invalid image format: {str(e)}")
            raise HTTPException(status_code=400, detail=f"Invalid image format: {str(e)}")


        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": query},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_image}"}}
                ]
            }
        ]

        def make_api_request(model):
            response = requests.post(
                GROQ_API_URL,
                json={
                    "model": model,
                    "messages": messages,
                    "max_tokens": 1000
                },
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "Content-Type": "application/json"
                },
                timeout=30
            )
            return response

        # Make requests to both models
        llama_response = make_api_request("meta-llama/llama-4-scout-17b-16e-instruct")
        llava_response = make_api_request("meta-llama/llama-4-scout-17b-16e-instruct")

        # Process responses
        responses = {}
        for model, response in [("llama", llama_response), ("llava", llava_response)]:
            if response.status_code == 200:
                result = response.json()
                answer = result["choices"][0]["message"]["content"]
                logger.info(f"Processed response from {model} API: {answer[:100]}...")
                responses[model] = answer
            else:
                logger.error(f"Error from {model} API: {response.status_code} - {response.text}")
                responses[model] = f"Error from {model} API: {response.status_code}"

        return JSONResponse(status_code=200, content=responses)

    except HTTPException as he:
        logger.error(f"HTTP Exception in compare: {str(he)}")
        raise he
    except Exception as e:
        logger.error(f"Unexpected error in upload_and_query: {str(e)}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")

@app.post("/api/compare")
async def compare_reports(
    request: Request, 
    image1: UploadFile = File(...), 
    info1: str = Form(default=""),
    image2: UploadFile = File(...), 
    info2: str = Form(default=""),
    query: str = Form(...)
):
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        # Read and encode first image
        img1_content = await image1.read()
        if not img1_content:
            raise HTTPException(status_code=400, detail="First image is empty")
        encoded_img1 = base64.b64encode(img1_content).decode("utf-8")
        Image.open(io.BytesIO(img1_content)).verify()

        # Read and encode second image
        img2_content = await image2.read()
        if not img2_content:
            raise HTTPException(status_code=400, detail="Second image is empty")
        encoded_img2 = base64.b64encode(img2_content).decode("utf-8")
        Image.open(io.BytesIO(img2_content)).verify()

        # Check if this is a mock request
        is_mock = "[MOCK]" in query
        if is_mock:
            mock_diff = """### Blood Test Comparison

**Changes observed between First and Second Report:**

*   **Fasting Blood Sugar:** Increased from 95 mg/dL to 108 mg/dL (now in pre-diabetic range).
*   **HbA1c:** Increased from 5.4% to 5.8%.
*   **Total Cholesterol:** Decreased from 210 mg/dL to 195 mg/dL (improved).
*   **LDL (Bad Cholesterol):** Decreased from 135 mg/dL to 120 mg/dL (improved).
*   **Triglycerides:** Increased from 140 mg/dL to 165 mg/dL.
*   **Vitamin D:** Improved from 18 ng/mL to 32 ng/mL.

Overall, cardiovascular markers (Cholesterol) have improved, likely due to dietary changes or medication. However, glucose metabolism markers (Blood Sugar, HbA1c) and Triglycerides have worsened."""
            
            mock_action = """### Recommended Action Plan

1.  **Dietary Adjustments:**
    *   Limit simple carbohydrates and added sugars to address the rising fasting blood sugar.
    *   Reduce intake of processed foods and saturated fats to manage triglycerides.
    *   Increase dietary fiber (vegetables, whole grains) to stabilize glucose levels.

2.  **Lifestyle Changes:**
    *   Incorporate at least 150 minutes of moderate aerobic exercise (e.g., brisk walking) per week to improve insulin sensitivity.
    *   Maintain current sun exposure or supplement routine for Vitamin D, as levels are now stable.

3.  **Medical Follow-up:**
    *   Consult your primary care physician to discuss the pre-diabetic blood sugar levels and adjusting any medication.
    *   Consider a follow-up test in 3 months to monitor fasting glucose and HbA1c.

*Note: This is an AI-generated analysis. Always consult your healthcare provider before changing your treatment plan.*"""

            mock_html = f"{mock_diff}\n\n{mock_action}"
            return JSONResponse(status_code=200, content={
                "llama": mock_html,
                "llava": mock_html
            })

        # Construct the detailed prompt
        detailed_prompt = (
            f"You are a medical assistant tasked with comparing two medical reports based on the user's query.\n\n"
            f"USER QUERY: {query}\n\n"
            f"REPORT 1 CONTEXT: {info1 or 'No additional context provided'}\n"
            f"REPORT 2 CONTEXT: {info2 or 'No additional context provided'}\n\n"
            f"Please carefully analyze both images provided and address the user's query."
        )

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": detailed_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_img1}"}},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_img2}"}}
                ]
            }
        ]

        def make_api_request(model):
            response = requests.post(
                GROQ_API_URL,
                json={
                    "model": model,
                    "messages": messages,
                    "max_tokens": 1500
                },
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "Content-Type": "application/json"
                },
                timeout=45
            )
            return response

        # Make requests to both models just like the regular query
        llama_response = make_api_request("meta-llama/llama-4-scout-17b-16e-instruct")
        llava_response = make_api_request("meta-llama/llama-4-scout-17b-16e-instruct")

        responses = {}
        for model_name, response in [("llama", llama_response), ("llava", llava_response)]:
            if response.status_code == 200:
                result = response.json()
                answer = result["choices"][0]["message"]["content"]
                responses[model_name] = answer
            else:
                logger.error(f"Error from {model_name} API: {response.status_code} - {response.text}")
                responses[model_name] = f"Error from {model_name} API: {response.status_code}"

        return JSONResponse(status_code=200, content=responses)

    except HTTPException as he:
        logger.error(f"HTTP Exception in compare: {str(he)}")
        raise he
    except Exception as e:
        logger.error(f"Unexpected error in compare: {str(e)}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, port=8000)