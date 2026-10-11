"""Application guidance for every signed-in role."""
from fastapi import APIRouter, Depends, Request
from app.auth import current_user
from app.templating import templates

router=APIRouter(dependencies=[Depends(current_user)])

@router.get('/help')
def help_page(request:Request):
    return templates.TemplateResponse(request,'help.html',{})
