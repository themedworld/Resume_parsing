import base64
import io
import json
import re
import tempfile
import os
from datetime import datetime

import pdfplumber
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(
    title="CV Parser API",
    description="Parse un CV en PDF (base64) et retourne les informations structurées",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================
# MODÈLES
# ============================================

class CVRequest(BaseModel):
    file_base64: str  # PDF encodé en base64
    filename: str = "cv.pdf"

class CVResponse(BaseModel):
    filename: str
    language: str
    experience: str
    education: str
    years_experience: float
    years_education: float
    level: str

# ============================================
# PARSER
# ============================================

class CVParser:
    def __init__(self):
        now = datetime.now()
        self.current_year = now.year
        self.current_month = now.month

    def extract_text(self, file_bytes: bytes) -> str:
        text = ""
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                content = page.extract_text()
                if content:
                    text += content + "\n"
        return text

    def detect_language(self, text: str) -> str:
        french_words = ['expérience', 'formation', 'diplôme', 'compétences', 'entreprise']
        return 'fr' if any(w in text.lower() for w in french_words) else 'en'

    def extract_section(self, text: str, start_keywords: list, end_keywords: list = None) -> str:
        text_lower = text.lower()

        start_index = -1
        for keyword in start_keywords:
            idx = text_lower.find(keyword.lower())
            if idx != -1:
                start_index = idx
                break

        if start_index == -1:
            return ""

        if end_keywords is None:
            end_keywords = ['contact', 'certifications']

        end_index = len(text)
        for keyword in end_keywords:
            idx = text_lower.find(keyword.lower(), start_index + 10)
            if idx != -1 and idx < end_index:
                end_index = idx

        section = text[start_index:end_index]
        lines = section.split('\n')
        if lines:
            lines = lines[1:]

        return '\n'.join(lines).strip()

    def extract_years_experience(self, text: str) -> float:
        total_months = 0

        # "du DD/MM/YYYY au DD/MM/YYYY"
        pattern1 = r'du\s+(\d{1,2})/(\d{1,2})/(20\d{2})\s+au\s+(\d{1,2})/(\d{1,2})/(20\d{2})'
        for match in re.findall(pattern1, text, re.IGNORECASE):
            try:
                _, sm, sy, _, em, ey = [int(x) for x in match]
                months = (ey - sy) * 12 + (em - sm)
                total_months += max(0, months)
            except:
                pass

        # "Mois YYYY - Mois YYYY" ou "Mois YYYY - present"
        pattern2 = (
            r'(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre'
            r'|january|february|march|april|may|june|july|august|september|october|november|december)'
            r'\s+(20\d{2})\s*[-–—]\s*'
            r'(?:present|janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre'
            r'|january|february|march|april|may|june|july|august|september|october|november|december)?\s*(20\d{2})?'
        )
        for sy, ey_str in re.findall(pattern2, text, re.IGNORECASE):
            sy = int(sy)
            ey = self.current_year if not ey_str else int(ey_str)
            total_months += max(0, ey - sy) * 12

        # "YYYY - YYYY" ou "YYYY - present"
        for sy, ey in re.findall(r'(20\d{2})\s*[-–—]\s*(20\d{2}|present)', text, re.IGNORECASE):
            start = int(sy)
            end = self.current_year if ey.lower() == 'present' else int(ey)
            total_months += max(0, end - start) * 12

        # "de YYYY à YYYY"
        for sy, ey in re.findall(r'de\s+(20\d{2})\s+(?:à|a|to)\s+(20\d{2})', text, re.IGNORECASE):
            total_months += max(0, int(ey) - int(sy)) * 12

        return round(total_months / 12, 1) if total_months > 0 else 0.0

    def extract_years_education(self, text: str) -> float:
        total_months = 0

        # "de YYYY à YYYY"
        for sy, ey in re.findall(r'de\s+(20\d{2})\s+(?:à|a|to)\s+(20\d{2})', text, re.IGNORECASE):
            total_months += max(0, int(ey) - int(sy)) * 12

        if total_months > 0:
            return round(total_months / 12, 1)

        # "Mois YYYY - Mois YYYY"
        pattern = (
            r'(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre'
            r'|january|february|march|april|may|june|july|august|september|october|november|december)'
            r'\s+(20\d{2})\s*[-–—]\s*'
            r'(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre'
            r'|january|february|march|april|may|june|july|august|september|october|november|december)'
            r'\s+(20\d{2})'
        )
        for sy, ey in re.findall(pattern, text, re.IGNORECASE):
            total_months += max(0, int(ey) - int(sy)) * 12

        if total_months > 0:
            return round(total_months / 12, 1)

        # "YYYY - YYYY"
        for sy, ey in re.findall(r'(20\d{2})\s*[-–—]\s*(20\d{2})', text, re.IGNORECASE):
            total_months += max(0, int(ey) - int(sy)) * 12

        if total_months > 0:
            return round(total_months / 12, 1)

        # "du DD/MM/YYYY au DD/MM/YYYY"
        pattern_full = r'du\s+(\d{1,2})/(\d{1,2})/(20\d{2})\s+au\s+(\d{1,2})/(\d{1,2})/(20\d{2})'
        for match in re.findall(pattern_full, text, re.IGNORECASE):
            try:
                _, sm, sy, _, em, ey = [int(x) for x in match]
                months = (ey - sy) * 12 + (em - sm)
                total_months += max(0, months)
            except:
                pass

        return round(total_months / 12, 1) if total_months > 0 else 0.0

    def estimate_level(self, years_exp: float) -> str:
        if years_exp < 2:
            return "Junior"
        elif years_exp < 5:
            return "Intermédiaire"
        else:
            return "Senior/Expert"

    def parse(self, file_bytes: bytes) -> dict:
        text = self.extract_text(file_bytes)
        language = self.detect_language(text)

        experience_text = self.extract_section(
            text,
            start_keywords=['experience', 'expérience', 'work experience', 'emploi'],
            end_keywords=['education', 'formation', 'certifications']
        )

        education_text = self.extract_section(
            text,
            start_keywords=['education', 'formation', 'academic', 'études', 'diplôme'],
            end_keywords=['certifications', 'contact']
        )

        years_exp = self.extract_years_experience(experience_text)
        years_edu = self.extract_years_education(education_text)
        level = self.estimate_level(years_exp)

        return {
            "language": language,
            "experience": experience_text[:1500],
            "education": education_text[:1000],
            "years_experience": years_exp,
            "years_education": years_edu,
            "level": level,
        }

# ============================================
# ENDPOINTS
# ============================================

@app.get("/")
def root():
    return {"message": "CV Parser API — POST /parse avec { file_base64: '...', filename: 'cv.pdf' }"}

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/parse", response_model=CVResponse)
def parse_cv(request: CVRequest):
    # Décoder base64
    try:
        # Supprimer le préfixe data URI si présent (ex: "data:application/pdf;base64,...")
        b64 = request.file_base64
        if "," in b64:
            b64 = b64.split(",", 1)[1]
        file_bytes = base64.b64decode(b64)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Base64 invalide: {str(e)}")

    # Vérifier que c'est un PDF
    if not file_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Le fichier n'est pas un PDF valide")

    # Parser
    try:
        parser = CVParser()
        result = parser.parse(file_bytes)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur de parsing: {str(e)}")

    return CVResponse(filename=request.filename, **result)